"""Record the PR's state from GitHub into the manifest (B217).

PR_CLOSEOUT -> FAILURE_TRIAGE needs `pr.ci_status` FAIL, and MAN-017 reads `pr.title`, but no command wrote the `pr`
block: a task with a failing CI check had no legal way out of PR_CLOSEOUT. This reads the PR with `gh` (never typed by
hand) and records url, title, head_sha, ci_status, the failing and pending checks, and the unresolved review threads.

  adlc pr record --pr <url | number> [--repo owner/name]

ci_status: FAIL when a check failed (failure, error, timed out, cancelled, startup failure, action required), else
PENDING when a check has not finished, else PASS. Skipped and neutral checks count as passed. When GitHub names the
checks the base branch requires, only those decide; a failing optional check is recorded in ci_optional_failed and
warned about (PRR-006). When the list cannot be read, or the branch requires none, every check decides.

A failing DCO check is read, not guessed at. "Too many commits to judge" and "a sign-off is missing" need different
people, and the answer is kept in `pr.dco`: admin-services#1398 was investigated from scratch twice.

  PRR-001  gh is missing, the PR cannot be read, or --pr / --repo is not a PR            BLOCK
  PRR-002  recorded: ci_status, failing checks, open threads                              INFO
  PRR-003  the PR's head is not the checkout's HEAD: CI ran on another commit             WARN
  PRR-004  GitHub's DCO app could not judge the PR (too many commits): a maintainer sets it   WARN
  PRR-005  GitHub's DCO check names commits without a valid sign-off                      WARN
  PRR-006  a check the base branch does not require failed                                WARN
  PRR-007  a check the base branch requires never reported: the merge stays blocked       WARN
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


def required_checks(repo: str, base: str) -> list[str] | None:
    """The checks branch protection and rulesets require on `base`. None when they cannot be read."""
    from urllib.parse import quote
    ref = quote(base, safe="")
    try:
        prot = (json.loads(_gh(["api", f"repos/{repo}/branches/{ref}"])).get("protection") or {})
        names = set((prot.get("required_status_checks") or {}).get("contexts") or [])
        for rule in json.loads(_gh(["api", f"repos/{repo}/rules/branches/{ref}"])):
            if rule.get("type") == "required_status_checks":
                names |= {c.get("context") for c in (rule.get("parameters") or {}).get("required_status_checks") or []}
        return sorted(n for n in names if n)
    except (RuntimeError, ValueError, AttributeError, TypeError, subprocess.SubprocessError):
        return None


def _name(check: dict) -> str:
    return str(check.get("name") or check.get("context") or "?")


def dco_verdict(summary: str) -> str:
    """`unknown` when the app says it could not evaluate the PR, else `failed`."""
    low = " ".join((summary or "").lower().split())
    return "unknown" if "could not be evaluated" in low or "verdict is unknown" in low else "failed"


def read_dco(repo: str, number: int, sha: str) -> dict:
    """What GitHub's DCO check says about this head, and how many commits the PR has. Empty when it cannot be read."""
    try:
        runs = json.loads(_gh(["api", f"repos/{repo}/commits/{sha}/check-runs?check_name=DCO"])).get("check_runs") or []
        summary = str(((runs[0] if runs else {}).get("output") or {}).get("summary") or "")
        commits = json.loads(_gh(["api", f"repos/{repo}/pulls/{number}"])).get("commits")
    except (RuntimeError, ValueError, AttributeError, TypeError, subprocess.SubprocessError):
        return {}
    return {"summary": summary, "commits": commits} if summary else {}


def _dco(view: dict, rec: dict, failed: list[str], res: Result) -> None:
    if "DCO" not in failed:
        rec.pop("dco", None)
        return
    seen = view.get("dco") or {}
    if not seen.get("summary"):
        return
    verdict, before = dco_verdict(seen["summary"]), rec.get("dco") or {}
    rec["dco"] = {"verdict": verdict, "commits": seen.get("commits"), "head_sha": rec.get("head_sha") or "",
                  "reason": " ".join(seen["summary"].split())[:300]}
    if verdict == "unknown":
        again = " The same as on the last read: no new investigation is needed." if before.get("verdict") == verdict else ""
        res.add("PRR-004", WARN, f"GitHub's DCO app could not judge this PR ({seen.get('commits') or '?'} commits; it reads "
                f"at most 250). This is not a missing sign-off.{again} Ask a maintainer to set the DCO check to pass from "
                "its details page. Another push, a re-run or adding sign-offs to imported commits does not fix it")
    else:
        res.add("PRR-005", WARN, "GitHub's DCO check found commits without a valid sign-off. `adlc dco --manifest <m>` lists "
                "them in one call: this task's as DCO-001/002, the ones below its base per author as DCO-004")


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
                           "url,title,headRefOid,baseRefName,state,statusCheckRollup"]))
    if view.get("baseRefName"):
        view["required_checks"] = required_checks(repo, view["baseRefName"])
    if "DCO" in ci_status(view.get("statusCheckRollup") or [])[1] and view.get("headRefOid"):
        view["dco"] = read_dco(repo, number, view["headRefOid"])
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
    checks = view.get("statusCheckRollup") or []
    status, failed, pending = ci_status(checks)
    all_failed, optional, missing = failed, [], []
    required = set(view.get("required_checks") or [])
    if required:                                                 # unknown or none: every check decides, as before
        status, failed, _ = ci_status([c for c in checks if _name(c) in required])
        optional = [n for n in all_failed if n not in failed]
        missing = sorted(required - {_name(c) for c in checks})
    with manifest_lock(path):
        doc = _load(path)
        rec = doc.setdefault("pr", {})
        rec.update(url=view.get("url") or rec.get("url") or f"https://github.com/{full}/pull/{number}",
                   ci_status=status, ci_failed=failed, ci_pending=pending,
                   ci_optional_failed=optional, ci_optional_failed_count=len(optional), ci_required_missing=missing,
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
        _dco(view, rec, all_failed, res)
        if optional:
            res.add("PRR-006", WARN, f"not required on the base branch, but failing: {', '.join(optional)}. It does not hold "
                                     "PR_CLOSEOUT; tell the person, and triage it when this change caused it")
        if missing:
            res.add("PRR-007", WARN, f"required on the base branch, but never reported on this PR: {', '.join(missing)}. "
                                     "GitHub keeps the merge blocked; if the PR removed the job, a maintainer drops it from "
                                     "the required checks")
        res.add("PRR-002", INFO, f"CI {status}" + (f"; failed: {', '.join(failed)}" if failed else "")
                + (f"; still running: {', '.join(pending)}" if pending else "")
                + (f"; unresolved threads {rec['unresolved_threads']}" if "unresolved_threads" in rec else ""))
        return _save_locked(path, doc, res, f"pr {rec['url']}: CI {status}")
