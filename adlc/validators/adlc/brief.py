"""What the next session is given, and what closeout still owes.

  HND-001  a task on 1.3.0 or newer leaves a state with no current handoff          BLOCK
  HND-002  packets/HANDOFF.md is missing a section                                  BLOCK
  HND-003  the handoff text, printed by status                                      INFO
  STS-004  repo, branch, approved paths, and the approvals on record                INFO
  CLS-001  PR closeout has a finding with no later home, or no usage.json           WARN
  GRD-022  a write to a file that is on the base branch and listed in module.yaml frozen

A task with no adlc_version, or a version before 1.3.0, is not held to the handoff.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .exceptions import live
from .result import BLOCK, INFO, WARN, Result

SECTIONS = ("Objective", "Done", "Decisions", "Files", "Checks", "Open", "Next")
CLOSE = {"WAITING_FOR_USER", "PR_CLOSEOUT"}


def strict(doc: dict) -> bool:
    parts = []
    for piece in str(doc.get("adlc_version") or "0").split(".")[:3]:
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts) >= (1, 3, 0)


def handoff_path(manifest_path: str) -> Path:
    return Path(manifest_path).resolve().parent / "packets" / "HANDOFF.md"


def handoff_problems(manifest_path: str, doc: dict) -> list[str]:
    path = handoff_path(manifest_path)
    if not path.is_file() or path.stat().st_size == 0:
        return ["packets/HANDOFF.md is missing"]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [f"packets/HANDOFF.md cannot be read: {exc}"]
    missing = [name for name in SECTIONS if f"## {name}" not in text]
    state = str(doc.get("current_state") or "")
    problems = []
    if missing:
        problems.append("packets/HANDOFF.md needs " + ", ".join(f"## {name}" for name in missing))
    if state and not re.search(rf"(?<![A-Za-z0-9_]){re.escape(state)}(?![A-Za-z0-9_])", text):
        problems.append(f"packets/HANDOFF.md does not name {state}")
    return problems


def handoff_text(manifest_path: str, limit: int = 2000) -> str:
    path = handoff_path(manifest_path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[handoff clipped]"


def _git(repo: str, *args: str) -> str:
    try:
        proc = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8", timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def facts(doc: dict, manifest_path: str = "") -> str:
    lines = [f"task {doc.get('task_id')}", f"state {doc.get('current_state')}"]
    repos = (doc.get("scope") or {}).get("repositories") or []
    repo = ""
    if repos and isinstance(repos[0], dict):
        repo = str(repos[0].get("path") or "")
    if repo and Path(repo).is_dir():
        branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        head = _git(repo, "rev-parse", "HEAD")
        lines.append(f"repo {repo}")
        if branch or head:
            lines.append(f"branch {branch} {head[:12]}".strip())
    paths = (doc.get("scope") or {}).get("approved_paths") or []
    lines.append("approved_paths: " + (", ".join(str(p) for p in paths) or "none"))
    approvals = [f"{a.get('action')} by {a.get('approver')} at {a.get('timestamp')}"
                 for a in doc.get("approvals") or []
                 if isinstance(a, dict) and a.get("approver") and not a.get("consumed_by")]
    lines.append("approvals: " + ("; ".join(approvals) or "none"))
    if manifest_path:
        note = Path(manifest_path).resolve().parent / "packets" / "REPO.md"
        try:
            text = note.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            text = ""
        if text:
            lines.append("repo note: " + (text if len(text) <= 500 else text[:500] + "\n...[repo note clipped]"))
    return "\n".join(lines)


def on_transition(manifest_path: str, doc: dict, to_state: str, res: Result) -> None:
    if not strict(doc):
        return
    src = str(doc.get("current_state") or "")
    if src == "INTAKE":
        return
    problems = handoff_problems(manifest_path, doc)
    if problems:
        res.add("HND-001", BLOCK, f"leaving {src}: " + "; ".join(problems),
                remediation="write packets/HANDOFF.md with ## " + ", ## ".join(SECTIONS) + f", and name {src}")
    if to_state == "PR_CLOSEOUT":
        orphans = orphan_findings(doc)
        if orphans:
            res.add("CLS-001", WARN, "findings with no later home: " + ", ".join(orphans),
                    remediation="set follow_up to a task id, or record the finding in the module known-issues file")
        if not (Path(manifest_path).resolve().parent / "usage.json").is_file():
            res.add("CLS-001", WARN, "no usage.json",
                    remediation="adlc usage --manifest <task> --transcript <session.jsonl>")


def orphan_findings(doc: dict) -> list[str]:
    found = []
    rows = (doc.get("reviews") or {}).get("findings") or {}
    if isinstance(rows, dict):
        for review, items in rows.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                status = str(item.get("status") or "open").lower()
                if status not in {"open", "fail", "failed"}:
                    continue
                if item.get("follow_up") or item.get("home"):
                    continue
                found.append(str(item.get("id") or review))
    return found


def housekeeping(manifest_path: str) -> Result:
    """The closeout list. A missing handoff blocks a 1.3.0 task. The other gaps warn."""
    import json
    res = Result("housekeeping", inputs={"manifest": manifest_path})
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Result.not_run("housekeeping", f"cannot read manifest: {exc}")
    problems = handoff_problems(manifest_path, doc)
    if problems and strict(doc):
        res.add("HND-001", BLOCK, "; ".join(problems),
                remediation="write packets/HANDOFF.md with the seven sections, naming the current state")
    elif problems:
        res.add("HND-002", INFO, "; ".join(problems))
    orphans = orphan_findings(doc)
    if orphans:
        res.add("CLS-001", WARN, "findings with no later home: " + ", ".join(orphans),
                remediation="set follow_up to a task id, or record the finding in the module known-issues file")
    usage = Path(manifest_path).resolve().parent / "usage.json"
    if not usage.is_file():
        res.add("CLS-001", WARN, "no usage.json", remediation="adlc usage --manifest <task> --transcript <session.jsonl>")
    if not res.findings:
        res.add("CLS-001", INFO, "handoff, findings, and usage.json are in place")
    return res.finish()


def _base_commit(doc: dict, repo: str) -> str:
    scope = doc.get("scope") or {}
    if scope.get("base_commit"):
        return str(scope["base_commit"])
    for entry in scope.get("repositories") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("path") and str(Path(entry["path"]).resolve()) != str(Path(repo).resolve()):
            continue
        for key in ("baseline_commit", "base_commit"):
            if entry.get(key):
                return str(entry[key])
    return ""


def on_base(repo: str, rel: str, base: str) -> bool:
    if not repo or not rel or not base:
        return False
    try:
        proc = subprocess.run(["git", "-C", repo, "cat-file", "-e", f"{base}:{rel}"],
                              capture_output=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def frozen_globs(repo: str) -> list[str]:
    from .workspace import module_config
    raw = module_config(repo).get("frozen") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(item) for item in raw if item]


def frozen_reason(doc: dict, repo: str, rel: str, globs: list[str] | None = None) -> str:
    """A non-empty reason when `rel` is frozen on the base branch and no live exception names it. A caller with many
    paths passes the repository's `frozen_globs`."""
    from .change_scope import _match
    if globs is None:
        globs = frozen_globs(repo)
    if not any(_match(rel, pattern) for pattern in globs):
        return ""
    base = _base_commit(doc, repo)
    if not on_base(repo, rel, base):
        return ""
    for exc in doc.get("exceptions") or []:
        if not isinstance(exc, dict) or exc.get("gate") != "frozen_file" or not live(exc, doc):
            continue
        if _match(rel, str(exc.get("scope") or "")):
            return ""
    return f"{rel} is on the base branch and frozen by .adlc/module.yaml"
