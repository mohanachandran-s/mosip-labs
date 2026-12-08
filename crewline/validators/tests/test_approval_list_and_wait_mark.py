"""I74: `approval list` shows recorded approvals and exceptions, not only open requests. I75: the PreCompact brief
names a wait mark only while it is the latest step."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from crewline import records, session


def test_list_shows_recorded(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    assert records.approval_add(m, "design", "mohan", "design reviewed", "DESIGN.md").status == "PASS"
    records.approval_add(m, "", "mohan", "budget", "", "token_budget", True, no_follow_up="raise only")
    msgs = [f.message for f in records.approval_list(m).findings]
    assert any("recorded approval design by mohan" in x for x in msgs)
    assert any("recorded exception token_budget by mohan" in x for x in msgs)


def _brief(tmp_path, marks):
    d = doc()
    d["usage_marks"] = marks
    return session.task_brief(Path(write(tmp_path, d)))


def test_old_wait_mark_is_not_reported(tmp_path):
    old = [{"label": "wait: tracker.system", "at": "1"}, {"label": "design", "at": "2"}]
    assert "Last wait mark" not in _brief(tmp_path, old)
    assert "Last wait mark: wait: Q4" in _brief(tmp_path, old + [{"label": "wait: Q4", "at": "3"}])
