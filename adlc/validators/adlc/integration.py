"""Feature integration disposition and already-merged dependencies.

Disposition (gate integration_disposition, leaving IMPACT_ANALYSIS on the feature path only):

  INT-001  a feature has no integration_dispositions rows                                          BLOCK
  INT-002  reuse/extend has no path:symbol target                                                  BLOCK
  INT-003  reuse/extend target file is not in the task repo                                        BLOCK
  INT-004  reuse/extend symbol text is not in that file                                            BLOCK
  INT-005  build or none has an empty reason                                                       BLOCK
  INT-006  build has a non-empty target                                                            BLOCK
  MAN-001  the manifest fails its schema (every JSON path, before any row is read)                BLOCK

Dependencies (gate dependencies_merged, feature REPO_READY -> IMPLEMENTATION; read again for a dependency upgrade there
and at COMMIT_PR, I175):

  HD-001   a hard dependency has no commit SHA, or the value is a pull-request URL                 BLOCK
  HD-002   that SHA is not an ancestor of the chosen base branch in that repo                      BLOCK
  MAN-001  schema violations, reported first                                                       BLOCK

An empty hard_dependencies list means there are none. A hand-written merged flag is ignored.
Other task types are subject to neither. A crash or a missing repo/base is NOT_RUN, never PASS.

  python -m adlc integration-disposition --manifest <task-manifest.json>
  python -m adlc dependencies-merged --manifest <task-manifest.json>
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .manifest import schema_errors
from .result import BLOCK, Result

FEATURE = "feature"
DEPENDENCY_TYPES = {FEATURE, "dependency-upgrade", "dependency-upgrade-fast"}
SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _load(manifest_path: str, validator: str) -> tuple[dict | None, Result | None]:
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, Result.not_run(validator, str(e))
    return doc, None


def _schema(doc: dict, res: Result) -> bool:
    for err in schema_errors(doc) or []:
        res.add("MAN-001", BLOCK, err, remediation="fix the manifest (templates/task-manifest.schema.json), then re-run")
    return not res.findings


def _task_repo(doc: dict) -> str:
    repos = (doc.get("scope") or {}).get("repositories") or []
    for role in ("primary", None):
        for r in repos:
            path = r.get("path") or ""
            if path and (role is None or r.get("role", "primary") == role):
                return path
    for w in (doc.get("workspace") or {}).get("worktrees") or []:
        if w.get("purpose") == "task" and not w.get("removed_at") and w.get("path"):
            return w["path"]
    return (doc.get("workspace") or {}).get("clone") or ""


def _split_target(target: str) -> tuple[str, str]:
    text = (target or "").strip()
    if not text or ":" not in text:
        return text, ""
    path, symbol = text.rsplit(":", 1)
    return path.strip(), symbol.strip()


def disposition(manifest_path: str) -> Result:
    """integration_disposition. Feature only; other task types pass."""
    res = Result("integration-disposition", inputs={"manifest": manifest_path})
    doc, failed = _load(manifest_path, res.validator)
    if failed:
        return failed
    try:
        return _disposition(doc, res)
    except Exception as e:
        return Result.not_run(res.validator, f"{type(e).__name__}: {e}")


def _disposition(doc: dict, res: Result) -> Result:
    if not _schema(doc, res):
        return res.finish()
    if (doc.get("task_type") or "test-automation") != FEATURE:
        return res.finish()
    rows = doc.get("integration_dispositions")
    if not isinstance(rows, list):
        rows = []
    if not rows:
        res.add("INT-001", BLOCK, "feature integration_dispositions is empty: record reuse, extend, build, or none "
                "for each behaviour before leaving IMPACT_ANALYSIS",
                remediation="the impact analyst writes the rows from the source it read; do not invent them after coding starts")
        return res.finish()
    repo = _task_repo(doc)
    needs_file = False
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        path, symbol = _split_target(row.get("target") or "")
        reason = (row.get("reason") or "").strip()
        where = f"$.integration_dispositions[{i}]"
        if kind in ("reuse", "extend"):
            needs_file = True
            if not path or not symbol:
                res.add("INT-002", BLOCK, f"{kind} needs target \"path:symbol\"", path=where,
                        remediation="point at a file and a symbol in the task repo, or use build with a reason")
                continue
            rel = Path(path)
            if rel.is_absolute() or ".." in rel.parts:
                res.add("INT-003", BLOCK, f"{kind} target {path!r} is outside the task repo", path=where)
                continue
            if not repo:
                continue
            fp = Path(repo) / rel
            if not fp.is_file():
                res.add("INT-003", BLOCK, f"{kind} target file {path} is not in the task repo", path=where, evidence=repo)
                continue
            text = fp.read_text(encoding="utf-8", errors="replace")
            if symbol not in text:
                res.add("INT-004", BLOCK, f"{kind} symbol {symbol!r} is not in {path}", path=where, evidence=path)
        elif kind == "build":
            if path or symbol:
                res.add("INT-006", BLOCK, "build requires an empty target", path=where,
                        remediation="a file that already exists is reuse or extend; build records why there is nothing to extend")
            if not reason:
                res.add("INT-005", BLOCK, "build requires a non-empty reason", path=where)
        elif kind == "none" and not reason:
            res.add("INT-005", BLOCK, "none requires a non-empty reason", path=where)
    if needs_file and not repo and not any(f.severity == BLOCK for f in res.findings):
        return Result.not_run(res.validator, "scope.repositories[].path (or workspace clone) is not recorded; "
                              "cannot check reuse/extend targets")
    res.inputs["rows"] = len(rows)
    return res.finish()


def _bad_sha(item: dict) -> str | None:
    raw = item.get("sha") if isinstance(item, dict) else None
    if raw is None or str(raw).strip() == "":
        return "no SHA"
    text = str(raw).strip()
    if "://" in text or text.startswith("git@") or "/pull/" in text or re.search(r"#\d+$", text):
        return "pull-request URL is not a commit SHA"
    if not SHA.fullmatch(text):
        return "not a commit SHA"
    return None


def _match_repo(doc: dict, item: dict) -> tuple[str, str, str]:
    """Checkout path, base branch, and upstream remote for one hard dependency."""
    repos = (doc.get("scope") or {}).get("repositories") or []
    name = str(item.get("repo") or item.get("name") or "").strip()
    match = next((r for r in repos if name and name in (r.get("name"), r.get("path"))), None)
    path = (match or {}).get("path") or ""
    if not path and name and Path(name).exists():
        path = name
    remote = (match or {}).get("upstream_remote") or "upstream"
    base = (match or {}).get("base_branch") or ""
    if not base:
        recorded = [r for r in repos if r.get("base_branch")]
        if len(recorded) == 1:
            only = recorded[0]
            same = bool(path) and bool(only.get("path")) and Path(only["path"]) == Path(path)
            if same:
                base = only["base_branch"]
                remote = only.get("upstream_remote") or remote
                path = path or only.get("path") or ""
    return path, base, remote


def _git(repo: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def _base_ref(repo: str, base: str, remote: str) -> str | None:
    for ref in (f"{remote}/{base}", base):
        if ref and _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0:
            return ref
    return None


def dependencies(manifest_path: str) -> Result:
    """dependencies_merged. Features and dependency upgrades; an empty list passes. Other task types pass."""
    res = Result("dependencies-merged", inputs={"manifest": manifest_path})
    doc, failed = _load(manifest_path, res.validator)
    if failed:
        return failed
    try:
        return _dependencies(doc, res)
    except Exception as e:
        return Result.not_run(res.validator, f"{type(e).__name__}: {e}")


def _dependencies(doc: dict, res: Result) -> Result:
    if not _schema(doc, res):
        return res.finish()
    if (doc.get("task_type") or "test-automation") not in DEPENDENCY_TYPES:
        return res.finish()
    rows = doc.get("hard_dependencies")
    if not isinstance(rows, list) or not rows:
        res.inputs["dependencies"] = 0
        return res.finish()
    pending: list[tuple[int, dict, str]] = []
    for i, item in enumerate(rows):
        why = _bad_sha(item if isinstance(item, dict) else {})
        if why:
            res.add("HD-001", BLOCK, f"hard dependency has {why}: a person must supply the commit SHA",
                    path=f"$.hard_dependencies[{i}]",
                    remediation="record the commit that is already on the base branch; a pull-request URL is not accepted")
            continue
        pending.append((i, item, str(item.get("sha")).strip()))
    if not pending:
        return res.finish()
    missing_repo = False
    for i, item, sha in pending:
        path, base, remote = _match_repo(doc, item)
        where = f"$.hard_dependencies[{i}]"
        if not path or not Path(path).is_dir():
            missing_repo = True
            continue
        if not base:
            return Result.not_run(res.validator, f"{where}: chosen base branch is not recorded on scope.repositories[]")
        ref = _base_ref(path, base, remote)
        if not ref:
            return Result.not_run(res.validator, f"{where}: base branch {base!r} is not in {path}")
        code = _git(path, "merge-base", "--is-ancestor", sha, ref).returncode
        if code == 0:
            continue
        if code == 1:
            res.add("HD-002", BLOCK, f"{sha} is not an ancestor of {ref} in {path}", path=where, evidence=f"{sha} {ref}")
            continue
        return Result.not_run(res.validator, f"git merge-base --is-ancestor {sha} {ref} exited {code}")
    if missing_repo and not any(f.severity == BLOCK for f in res.findings):
        return Result.not_run(res.validator, "hard dependency repo is not a checkout on this machine")
    res.inputs["dependencies"] = len(rows)
    return res.finish()
