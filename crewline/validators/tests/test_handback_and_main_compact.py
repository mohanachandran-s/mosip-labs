"""B153: a subagent that handed back is finished at once (USE-011 WARN), not after 30 silent minutes.
B154: USE-013 asks the main session to compact only for the main session's own context."""
from __future__ import annotations

import json
from pathlib import Path

from crewline import usage

AGENT = "a98011c53de9f29f4"


def _line(ts, content):
    return json.dumps({"type": "user", "timestamp": ts, "message": {"role": "user", "content": content}}) + "\n"


def test_handback_and_task_notification_are_found(tmp_path):
    t = tmp_path / "s.jsonl"
    t.write_text(
        _line("2026-12-08T05:57:33.000Z", f'Another Claude session sent a message:\n<agent-message from="{AGENT}">\n'
                                          "[Subagent hand-back] The text below ...")
        + _line("2026-12-08T05:57:40.000Z", "<task-notification>\n<task-id>b0c1d2e3f4</task-id>\n"
                                            "<status>completed</status>\n</task-notification>")
        + _line("2026-12-08T05:58:00.000Z", "<task-notification>\n<task-id>ffff0000aaaa</task-id>\n"
                                            "<status>running</status>"), encoding="utf-8")
    back = usage.handed_back([str(t)])
    assert set(back) == {f"agent-{AGENT}", "agent-b0c1d2e3f4"}


def test_finished_right_after_handback_but_not_after_a_resume():
    last = {"main": 1000.0, "agent-x": 500.0}
    assert usage._finished("agent-x", last, {}, {"agent-x": 600.0})
    assert not usage._finished("agent-x", {"main": 1000.0, "agent-x": 700.0}, {}, {"agent-x": 600.0})
    assert not usage._finished("agent-x", last, {}, {})          # no hand-back and only 500 s silent


def test_compact_hint_reads_only_the_main_session(tmp_path):
    m = tmp_path / "task-manifest.json"
    m.write_text("{}", encoding="utf-8")
    data = {"budget": {"context_warn": 150000},
            "by_agent": {"main": {"peak_context": 90000}, f"agent-{AGENT}": {"peak_context": 281131}}}
    (tmp_path / "usage.json").write_text(json.dumps(data), encoding="utf-8")
    assert usage.compact_hint(str(m)) == ""
    data["by_agent"]["main"]["peak_context"] = 200000
    (tmp_path / "usage.json").write_text(json.dumps(data), encoding="utf-8")
    assert "main session context 200,000" in usage.compact_hint(str(m))
    # B160: after /compact the latest context is what counts, not the old peak
    data["by_agent"]["main"]["last_context"] = 60000
    (tmp_path / "usage.json").write_text(json.dumps(data), encoding="utf-8")
    assert usage.compact_hint(str(m)) == ""
