"""Append-only record of commands, approvals, and gate changes.

The log sits beside the task directory, not inside it, so rewriting task-manifest.json
and its checksum does not erase what happened.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

_SECRET = re.compile(r"(?i)\b(api[_-]?key|password|secret|token|authorization)\b\s*[:=]\s*\S+")


def log_path(manifest_path: str) -> Path:
    task = Path(manifest_path).resolve().parent
    return task.parent / "audit" / f"{task.name}.jsonl"


def mask(text: str) -> str:
    return _SECRET.sub(lambda m: f"{m.group(1)}=***", text or "")


def append(manifest_path: str, kind: str, summary: str) -> None:
    path = log_path(manifest_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "task_id": Path(manifest_path).resolve().parent.name,
            "kind": kind,
            "summary": mask(summary)[:500],
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        return
