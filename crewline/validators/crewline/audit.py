"""Append-only record of commands, approvals, and gate changes.

The log sits beside the task directory, not inside it, so rewriting task-manifest.json
and its checksum does not erase what happened. A task whose own name is audit keeps
its log one level further out, so the log is never a file inside that task.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

# A credential assignment hides the rest of the line. Quoted keys and values with
# spaces (authorization: Bearer <token>) have no safe end marker.
_SECRET = re.compile(
    r"""(?i)(["']?)(api[_-]?key|password|secret|token|authorization)\1\s*[:=].*"""
)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(
    r"(?<!\d)(?:"
    r"\(\d{3}\)\s*\d{3}[\s.-]?\d{4}"
    r"|(?:\+\d{1,3}[\s.-]?)?(?:\d{3}[\s.-]){2}\d{4}"
    r"|(?:\+\d{1,3}[\s.-]?)\d{10}"
    r")(?!\d)"
)


def log_path(manifest_path: str) -> Path:
    task = Path(manifest_path).resolve().parent
    parent = task.parent.parent if task.name == "audit" else task.parent
    return parent / "audit" / f"{task.name}.jsonl"


def mask(text: str) -> str:
    hidden = _SECRET.sub(lambda m: f"{m.group(2)}=***", text or "")
    hidden = _EMAIL.sub("***", hidden)
    return _PHONE.sub("***", hidden)


def snapshot(paths: list[Path]) -> list[tuple[Path, bytes | None]]:
    return [(path, path.read_bytes() if path.is_file() else None) for path in paths]


def restore(saved: list[tuple[Path, bytes | None]]) -> None:
    for path, data in saved:
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(data)


def append(manifest_path: str, kind: str, summary: str) -> None:
    """Append one line. An OSError propagates so the caller can undo the mutation."""
    path = log_path(manifest_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task_id": Path(manifest_path).resolve().parent.name,
        "kind": kind,
        "summary": mask(summary)[:500],
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def append_or_restore(manifest_path: str, kind: str, summary: str,
                      saved: list[tuple[Path, bytes | None]]) -> str:
    """Write the audit line. On failure put the saved files back and return the error."""
    try:
        append(manifest_path, kind, summary)
    except OSError as exc:
        restore(saved)
        return str(exc)
    return ""
