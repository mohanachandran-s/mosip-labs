"""crewline observe: a digest of a work session's turns since the mark, with signals first."""
from __future__ import annotations

import json

from crewline import observe


def _line(kind, content, ts="2026-12-08T09:10:58Z"):
    return json.dumps({"type": kind, "timestamp": ts, "message": {"content": content}})


def _transcript(tmp_path):
    f = tmp_path / "abcdef12-0000.jsonl"
    rows = [
        json.dumps({"type": "system"}),
        _line("assistant", [{"type": "text", "text": "Running the build."},
                            {"type": "tool_use", "input": {"command": "crewline run -- mvn verify"}}]),
        _line("user", [{"type": "tool_result", "content": "[FAIL] diff-coverage\n  BLOCK    DCV-002  a.java"}]),
        _line("user", "<task-notification><status>killed</status> was stopped because the system is low on memory"),
        _line("assistant", [{"type": "text", "text": "Should I record the approval?"}]),
    ]
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return f


def test_digest_signals_and_mark(tmp_path):
    f = _transcript(tmp_path)
    state = str(tmp_path / "mark.json")
    text, res = observe.digest(str(f), state=state)
    assert res.status == "PASS"
    assert "block DCV-002 at 3" in text and "killed" in text and "asks the person at lines 5" in text
    assert observe.read_mark(f, state) == 5
    text, _ = observe.digest(str(f), state=state)               # nothing new since the mark
    assert "lines 6..5" in text and "signals" not in text
    with f.open("a", encoding="utf-8") as fh:
        fh.write(_line("user", [{"type": "tool_result", "content": "Crewline guard: GRD-020: no"}]) + "\n")
    text, _ = observe.digest(str(f), state=state)
    assert "guard GRD-020 at 6" in text


def test_no_mark_and_unknown_session(tmp_path):
    f = _transcript(tmp_path)
    state = str(tmp_path / "mark.json")
    observe.digest(str(f), since=2, mark=False, state=state)
    assert observe.read_mark(f, state) == 0
    _, res = observe.digest("ffffffff-not-a-session", state=state)
    assert res.status == "FAIL" and res.findings[0].rule_id == "OBS-001"
    assert "/crewline:observe abc" in observe.start_command("abc")


def test_first_run_signals(tmp_path):
    """I88: the PMS-INTO-ADMIN run had a 2,300-char question cut at 1,500, a failed subagent and a read of
    test_integrity.py, none of them flagged."""
    f = tmp_path / "abcdef12-0001.jsonl"
    ask = "Two commands to record your yes. " + "x" * 2000 + " May I run them?"
    rows = [
        _line("user", "<task-notification><status>failed</status> You've hit your 5-hour limit · resets 10pm"),
        _line("assistant", [{"type": "tool_use", "input": {
            "command": "sed -n 1,9p /d/x/crewline/validators/crewline/test_integrity.py"}}]),
        _line("assistant", [{"type": "text", "text": ask}]),
    ]
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    text, res = observe.digest(str(f), state=str(tmp_path / "m.json"))
    assert "killed status>failed< at 1" in text and "limit hit your 5-hour limit" in text
    assert "source test_integrity.py at 2" in text
    assert ask in text and "more chars" not in text
    assert "1 question(s) to the person" in res.findings[0].message


def test_follow_wakes_on_turns_not_records(tmp_path, capsys):
    """B166: a subagent writes data-flow-records lines into the main transcript; --follow fired on each one."""
    f = _transcript(tmp_path)
    state = str(tmp_path / "mark.json")
    observe.digest(str(f), state=state)                          # mark at the end
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "data-flow-records", "records": []}) + "\n")
        fh.write(json.dumps({"type": "queue-operation", "operation": "enqueue"}) + "\n")
    observe.wait(str(f), quiet_s=0, poll_s=0.01, state=state, timeout_s=0.1)
    assert capsys.readouterr().out == ""
    with f.open("a", encoding="utf-8") as fh:
        fh.write(_line("assistant", [{"type": "text", "text": "Batch 11 done."}]) + "\n")
    observe.wait(str(f), quiet_s=0, poll_s=0.01, state=state, timeout_s=0.1)
    assert "1 new turn(s)" in capsys.readouterr().out
