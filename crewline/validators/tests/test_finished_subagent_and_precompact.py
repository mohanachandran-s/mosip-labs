"""MOSIP-45850 (partner-management-services) on Crewline 0.10.0: the task could never pass token_budget again.

B82: a subagent from an earlier session went over per_subagent. USE-011 stayed BLOCK, and the USE-014 hook refused every
Agent/SendMessage call while any subagent was over its cap, so "start a fresh subagent" (the documented fix) was refused
too. Spend already made cannot be undone: a finished subagent's overrun is history (WARN). Continuing that subagent
(SendMessage to it) is still refused.
B83: the PreCompact hook answered with hookSpecificOutput.hookEventName "PreCompact", which Claude Code rejects.
"""
import json

from test_sdlc import doc, write  # noqa: F401

from crewline import hook, usage
from crewline.result import BLOCK, WARN


def _call(ts, mid, inp):
    return json.dumps({"timestamp": ts, "message": {"id": mid, "model": "m", "usage": {
        "input_tokens": inp, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}})


def _sessions(tmp_path, sub_session="old", sub_times=("10:02", "10:03"), main_times=("10:01", "10:05")):
    """Two transcripts: an earlier session with an oversized subagent, and the current session."""
    old = tmp_path / "old.jsonl"
    old.write_text(_call(f"2026-12-02T{main_times[0]}:00Z", "m0", 10), encoding="utf-8")
    cur = tmp_path / "cur.jsonl"
    cur.write_text(_call(f"2026-12-02T{main_times[1]}:00Z", "m1", 10), encoding="utf-8")
    sub = tmp_path / sub_session / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-a5f7.jsonl").write_text(
        "\n".join(_call(f"2026-12-02T{t}:00Z", f"s{i}", 900) for i, t in enumerate(sub_times)), encoding="utf-8")
    d = doc(started_at="2026-12-02T10:00:00Z", usage={"budget": {"per_subagent": 1000, "context_warn": 10**9}})
    return write(tmp_path, d), [str(old), str(cur)]


def _use011(res):
    return [f for f in res.findings if f.rule_id == "USE-011"]


def test_subagent_of_an_earlier_session_is_history_not_a_block(tmp_path):
    m, trs = _sessions(tmp_path, sub_session="old")
    res = usage.report(m, trs)
    (f,) = _use011(res)
    assert f.severity == WARN and "finished" in f.message
    assert json.loads((tmp_path / "usage.json").read_text())["by_agent"]["agent-a5f7"]["finished"] is True


def test_subagent_still_running_in_this_session_blocks(tmp_path):
    m, trs = _sessions(tmp_path, sub_session="cur", sub_times=("10:04", "10:06"))
    (f,) = _use011(usage.report(m, trs))
    assert f.severity == BLOCK


def test_subagent_silent_while_the_session_went_on_is_finished(tmp_path):
    m, trs = _sessions(tmp_path, sub_session="cur", sub_times=("10:02", "10:03"), main_times=("10:01", "11:00"))
    (f,) = _use011(usage.report(m, trs))
    assert f.severity == WARN


def test_hook_lets_a_fresh_subagent_start_but_refuses_continuing_the_old_one(tmp_path):
    m, trs = _sessions(tmp_path, sub_session="old")
    usage.report(m, trs)                                    # writes usage.json with by_agent[...]["finished"]
    spawn = usage.hook_check(m, "Agent", "PreToolUse")
    assert not [f for f in spawn.findings if f.rule_id == "USE-014" and f.severity == BLOCK]
    cont = usage.hook_check(m, "SendMessage", "PreToolUse", target="a5f7")
    assert [f for f in cont.findings if f.rule_id == "USE-014" and f.severity == BLOCK]
    other = usage.hook_check(m, "SendMessage", "PreToolUse", target="b111")
    assert not [f for f in other.findings if f.rule_id == "USE-014" and f.severity == BLOCK]


def test_hook_reads_the_sendmessage_target_and_subagent_stop_id():
    assert hook._agent_target({"tool_name": "SendMessage", "tool_input": {"to": "a5f7"}}) == "a5f7"
    assert hook._agent_target({"hook_event_name": "SubagentStop", "agent_id": "a5f7"}) == "a5f7"
    assert hook._agent_target({"agent_transcript_path": "/x/subagents/agent-a5f7.jsonl"}) == "agent-a5f7"
    assert usage._names_agent("agent-a5f7", "a5f7") and usage._names_agent("agent-a5f7", "agent-a5f7")
    assert not usage._names_agent("agent-a5f7", "a5f8")


def test_precompact_hook_output_is_valid_for_claude_code():
    out = hook.to_claude({"user_message": "resume written", "additional_context": "resume written"}, "PreCompact")
    assert out == {"systemMessage": "resume written"}
    assert "hookSpecificOutput" not in out
    session = hook.to_claude({"additional_context": "ctx"}, "SessionStart")
    assert session["hookSpecificOutput"]["hookEventName"] == "SessionStart"
