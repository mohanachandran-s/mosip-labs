"""I60: a person's decision is approved by their own click on the exact command, not by retyping it.

The main session runs `decide --apply` (and the other decision commands) itself; the hook answers "ask", so Claude
Code (or Cursor) shows the person the command with Allow / Deny. A subagent is refused. With permission prompts off
(bypassPermissions, dontAsk, plan) the hook refuses and the person types the command with `!`, as before.
"""
import pytest

from adlc import hook
from adlc.guard import person_decision


@pytest.mark.parametrize("command, label", [
    ("adlc decide --id X --file f.yaml --apply", "decide --apply"),
    ('cd "/d/x" && adlc approval add --for design --approver M --reason r', "approval add"),
    ('"D:/a/bin/adlc.cmd" tracker link --id X --key K', "tracker link/waive"),
    ("python -m adlc limitation add --id X --by M", "limitation add"),
    ("adlc regression-decision --fix --approver M", "regression-decision"),
    ("adlc status && adlc decide --file f --apply", "decide --apply"),
    ('$c="D:\\x\\adlc.cmd"; & $c decide --id X --file f.yaml --apply', "decide --apply"),
    ('bash -c "adlc approval add --for x"', "approval add"),
])
def test_decision_commands_are_recognised(command, label):
    assert person_decision(command) == label


@pytest.mark.parametrize("command", [
    "adlc decide --id X --file f.yaml",                 # the preview records nothing
    "adlc manifest m --to DESIGN --apply",
    "adlc approval --help",
    'git commit -s -m "adlc approval add"',
    "grep -n 'approval add' notes.md",
    "cat > d.yaml <<'EOF'\nrun adlc approval add later\nEOF",
])
def test_other_commands_are_not_decisions(command):
    assert person_decision(command) == ""


def _shell(monkeypatch, command, **payload):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    monkeypatch.setattr(hook, "find_active_manifest", lambda cwd=None: None)
    return hook.handle("shell", {"tool_name": "Bash", "tool_input": {"command": command}, **payload})


@pytest.mark.parametrize("mode", ["default", "acceptEdits", "auto", ""])
def test_main_session_with_prompts_asks_the_person(monkeypatch, mode):
    out = _shell(monkeypatch, "adlc decide --id X --file f.yaml --apply", permission_mode=mode)
    assert out["permission"] == "ask" and "in your name" in out["user_message"]
    claude = hook.to_claude(out, "PreToolUse")["hookSpecificOutput"]
    assert claude["permissionDecision"] == "ask" and "APR-003" in claude["permissionDecisionReason"]


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk", "plan"])
def test_prompts_off_means_the_person_types_it(monkeypatch, mode):
    out = _shell(monkeypatch, "adlc approval add --for design", permission_mode=mode)
    assert out["permission"] == "deny" and "`!`" in out["agent_message"] and mode in out["agent_message"]


def test_a_subagent_is_refused(monkeypatch):
    out = _shell(monkeypatch, "adlc decide --file f --apply", permission_mode="default", agent_id="a1")
    assert out["permission"] == "deny" and "subagent" in out["agent_message"]
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    out = hook.handle("shell", {"tool_name": "Bash", "tool_input": {"command": "adlc decide --file f --apply"},
                                "permission_mode": "default"})
    assert out["permission"] == "deny"


def test_ordinary_commands_are_untouched(monkeypatch):
    assert _shell(monkeypatch, "adlc status", permission_mode="default") == {"permission": "allow"}
    assert _shell(monkeypatch, "adlc decide --file f", permission_mode="bypassPermissions") == {"permission": "allow"}
