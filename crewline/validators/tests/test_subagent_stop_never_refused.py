"""B108: a subagent over its budget is allowed to stop.

USE-014 on SubagentStop refused the stop of a builder over per_subagent ("hand back a progress packet"). The builder
had already handed back, so each refusal was one more turn: 1.27M -> 1.38M weighted in about 25 seconds on
MOSIP-45835, with no way to end. Stopping is the remedy for the overrun, so the stop is always allowed. Continuing such
a subagent with SendMessage stays refused (USE-014).
"""
import json

from test_sdlc import doc, write  # noqa: F401

from crewline import hook


def _over_budget_task(tmp_path, monkeypatch):
    m = write(tmp_path, doc(started_at="2020-01-01T00:00:00Z"))
    (tmp_path / "usage.json").write_text(json.dumps({
        "budget": {"per_task": 10**9, "per_subagent": 500_000, "context_warn": 150_000, "metric": "weighted"},
        "overall": {"weighted": 1_300_000, "budgeted": 1_300_000},
        "by_agent": {"agent-b1": {"budgeted": 1_300_000, "peak_context": 144_000}},
    }), encoding="utf-8")
    monkeypatch.setattr(hook, "find_active_manifest", lambda cwd=None: m)
    from crewline import usage
    monkeypatch.setattr(usage, "_refresh_from_transcripts", lambda path: None, raising=False)
    return m


def test_subagent_stop_is_allowed_even_over_budget(tmp_path, monkeypatch):
    _over_budget_task(tmp_path, monkeypatch)
    out = hook.handle("usage", {"hook_event_name": "SubagentStop", "agent_id": "b1"})
    assert out == {"permission": "allow"}
    assert hook.to_claude(out, "SubagentStop") == {}                  # nothing that blocks the stop


def test_send_message_to_that_subagent_is_still_refused(tmp_path, monkeypatch):
    _over_budget_task(tmp_path, monkeypatch)
    out = hook.handle("usage", {"hook_event_name": "PreToolUse", "tool_name": "SendMessage",
                                "tool_input": {"to": "agent-b1"}})
    assert out["permission"] == "deny" and "USE-014" in out["agent_message"]
