"""An exception counts only as the person approved it.

`bound_sha256` is the hash of the fields that grant the exception, taken when the record is written.
A later edit of those fields does not apply. A record from before 1.3.0 has no hash and still applies.
On 1.3.0 or newer, a missing hash does not apply: deleting it does not revive the exception.
"""
from __future__ import annotations

import hashlib
import json

BODY = ("action", "gate", "reason", "scope", "follow_up", "no_follow_up", "budget_limit", "budget_spent",
        "deferred_to", "targets", "test_ids", "bug", "kind", "gates", "paths", "repo_standing",
        "approver", "approver_type", "timestamp")
REPO_STANDING_GATES = {"deterministic_validation"}      # I159: a check of a part of the repository a task may not touch


def strict_task(doc: dict | None) -> bool:
    """True when this task is held to the 1.3.0 exception hash."""
    if not isinstance(doc, dict):
        return False
    parts = []
    for piece in str(doc.get("adlc_version") or "0").split(".")[:3]:
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts) >= (1, 3, 0)


def body(rec: dict) -> str:
    kept = {key: rec.get(key) for key in BODY if rec.get(key) not in (None, "", [], {})}
    return json.dumps(kept, sort_keys=True, ensure_ascii=False)


def bind(rec: dict) -> None:
    rec["bound_sha256"] = hashlib.sha256(body(rec).encode("utf-8")).hexdigest()


def live(rec: dict, doc: dict | None = None) -> bool:
    """True when this exception still says what was approved."""
    if not isinstance(rec, dict) or rec.get("removed_at"):
        return False
    bound = rec.get("bound_sha256")
    if not bound:
        return not strict_task(doc)
    return bound == hashlib.sha256(body(rec).encode("utf-8")).hexdigest()


def _touches(doc: dict, scope: str) -> bool | None:
    """Whether this task's change touches any of the comma-separated repository paths in `scope`; None when the task
    names no repository and base to compare."""
    from .gitio import changed_files
    paths = [p.strip().strip("/") for p in str(scope or "").split(",") if p.strip().strip("/")]
    sc = doc.get("scope") or {}
    repos = [r for r in sc.get("repositories") or [] if r.get("path")]
    if not paths or not repos:
        return None
    for r in repos:
        base = sc.get("base_commit") or r.get("baseline_commit") or r.get("base_commit") or ""
        if not base:
            return None
        try:
            names = changed_files(r["path"], base)
        except (RuntimeError, OSError):
            return None
        if any(n == p or n.startswith(p + "/") for n in names for p in paths):
            return True
    return False


def repo_standing(doc: dict, gate: str, tasks_dir=None) -> dict | None:
    """I159: an earlier task's exception on `gate` recorded for the repository (`--for-repo`): it names the paths it
    is about (scope) and the follow-up that closes it. It covers a later task in the same task folder whose change
    touches none of those paths, until a person removes it in its own task. SYNCDATA-INTO-ADMIN and ARCH-REVIEW-FIXES
    asked the person for the same api-test coverage-matrix exception word for word; the second task changed no
    api-test file."""
    if gate not in REPO_STANDING_GATES:
        return None
    from pathlib import Path
    from .workspace import tasks_root
    root = Path(tasks_dir) if tasks_dir else tasks_root()
    for m in sorted(root.glob("*/task-manifest.json")):
        try:
            other = json.loads(m.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if other.get("task_id") == doc.get("task_id"):
            continue
        for e in other.get("exceptions") or []:
            if (e.get("gate") == gate and e.get("repo_standing") and e.get("follow_up") and e.get("approver")
                    and live(e, other) and _touches(doc, e.get("scope")) is False):
                return {**e, "from_task": other.get("task_id")}
    return None
