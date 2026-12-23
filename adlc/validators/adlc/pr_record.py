"""Record the PR's state from GitHub into the manifest (B217).

PR_CLOSEOUT -> FAILURE_TRIAGE needs `pr.ci_status` FAIL, and MAN-017 reads `pr.title`, but no command wrote the `pr`
block: a task with a failing CI check had no legal way out of PR_CLOSEOUT. This reads the PR with `gh` (never typed by
hand) and records url, title, head_sha, ci_status, the failing and pending checks, and the unresolved review threads.

  adlc pr record --pr <url | number> [--repo owner/name]

ci_status: FAIL when any check failed (failure, error, timed out, cancelled, startup failure, action required), else
PENDING when any check has not finished, else PASS. Skipped and neutral checks count as passed.

  PRR-001  gh is missing, the PR cannot be read, or --pr / --repo is not a PR            BLOCK
  PRR-002  recorded: ci_status, failing checks, open threads                              INFO
  PRR-003  the PR's head is not the checkout's HEAD: CI ran on another commit             WARN
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone

from .result import BLOCK, INFO, WARN, Result

FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ACTION_REQUIRED"}
PASSED = {"SUCCESS", "SKIPPED", "NEUTRAL"}
URL = re.compile(r"github\.com/([^/\s]+)/([^/\s]+)/pull/(\d+)")
THREADS = ("query($o:String!,$n:String!,$p:Int!){repository(owner:$o,name:$n){pullRequest(number:$p){"
           "reviewThreads(first:100){nodes{isResolved isOutdated}}}}}")


def _gh(args: list[str]) -> str:
    out = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", timeout=120)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip()[:300])
    return out.stdout


def ci_status(checks: list[dict]) -> tuple[str, list[str], list[str]]:
    failed, pending = [], []
    for c in checks:
        name = str(c.get("name") or c.get("context") or "?")
        state = str(c.get("conclusion") or c.get("state") or "").upper()
        if c.get("__typename") == "CheckRun" or "status" in c:
            if str(c.get("status") or "").upper() not in ("", "COMPLETED"):
                pending.append(name)
                continue
        if state in FAILED:
            failed.append(name)
        elif state not in PASSED:
            pending.append(name)
    return ("FAIL" if failed else "PENDING" if pending else "PASS"), sorted(set(failed)), sorted(set(pending))


def parse_pr(pr: str, repo: str | None) -> tuple[str, int]:
    m = URL.search(pr or "")
    if m:
        return f"{m.group(1)}/{m.group(2)}", int(m.group(3))
    num = str(pr or "").lstrip("#")
    if num.isdigit() and repo and "/" in repo:
        return repo, int(num)
    raise ValueError(f"--pr {pr!r}: give the PR URL, or its number with --repo owner/name")


def read(repo: str, number: int) -> dict:
    view = json.loads(_gh(["pr", "view", str(number), "--repo", repo, "--json",
                           "url,title,headRefOid,state,statusCheckRollup"]))
    owner, name = repo.split("/", 1)
    try:
        q = json.loads(_gh(["api", "graphql", "-f", f"query={THREADS}", "-F", f"o={owner}", "-F", f"n={name}",
                            "-F", f"p={number}"]))
        nodes = q["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        view["unresolved_threads"] = sum(1 for t in nodes if not t.get("isResolved"))
    except (RuntimeError, KeyError, TypeError, ValueError):
        view["unresolved_threads"] = None
    return view


def record(path: str, pr: str, repo: str | None = None, view: dict | None = None, repo_dir: str | None = None) -> Result:
    from .records import _load, _save_locked, manifest_lock
    res = Result("pr-record", inputs={"manifest": path, "pr": pr})
    try:
        full, number = parse_pr(pr, repo)
        if view is None:
            if not shutil.which("gh"):
                raise RuntimeError("gh is not on PATH")
            view = read(full, number)
    except (ValueError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as e:
        res.add("PRR-001", BLOCK, f"cannot read the PR: {e}", remediation="gh auth status; check --pr and --repo")
        return res.finish()
    status, failed, pending = ci_status(view.get("statusCheckRollup") or [])
    with manifest_lock(path):
        doc = _load(path)
        rec = doc.setdefault("pr", {})
        rec.update(url=view.get("url") or rec.get("url") or f"https://github.com/{full}/pull/{number}",
                   ci_status=status, ci_failed=failed, ci_pending=pending,
                   ci_read_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        if view.get("title"):
            rec["title"] = view["title"]
        if view.get("headRefOid"):
            rec["head_sha"] = view["headRefOid"]
        if isinstance(view.get("unresolved_threads"), int):
            rec["unresolved_threads"] = view["unresolved_threads"]
        if repo_dir and rec.get("head_sha"):
            try:
                from . import gitio
                head = gitio.git(repo_dir, "rev-parse", "HEAD").strip()
                if head and head != rec["head_sha"]:
                    res.add("PRR-003", WARN, f"the PR head {rec['head_sha'][:10]} is not HEAD {head[:10]}: "
                                             "CI ran on another commit; push first, or wait for CI on the new head")
            except Exception:                                    # a missing repo is not a reason to refuse the record
                pass
        res.add("PRR-002", INFO, f"CI {status}" + (f"; failed: {', '.join(failed)}" if failed else "")
                + (f"; still running: {', '.join(pending)}" if pending else "")
                + (f"; unresolved threads {rec['unresolved_threads']}" if "unresolved_threads" in rec else ""))
        return _save_locked(path, doc, res, f"pr {rec['url']}: CI {status}")
