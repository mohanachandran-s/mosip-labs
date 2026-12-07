"""B106: a reviewer subagent can record its readiness review.

The hook knew the call came from a subagent (agent_id) but set CREWLINE_SUBAGENT only in its own process, so the
`crewline review record --review design_readiness` command it allowed then failed REC-003 inside its own process.
"""
import io
import json
import os
import subprocess
import sys

from crewline import hook

CMD = "crewline review record --id X --review design_readiness --result PASS --reviewer dr-1"


def _run_hook(payload, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(hook, "handle", lambda mode, p, cwd=None: {"permission": "allow"})
    hook.main(["shell", "--claude"])
    return json.loads(capsys.readouterr().out)["hookSpecificOutput"]


def test_a_subagents_crewline_command_carries_the_mark(monkeypatch, capsys):
    out = _run_hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "agent_id": "a1",
                     "tool_input": {"command": CMD, "description": "d"}}, monkeypatch, capsys)
    assert out["permissionDecision"] == "allow"
    assert out["updatedInput"] == {"command": "export CREWLINE_SUBAGENT=1 CREWLINE_REVIEWER=a1; " + CMD, "description": "d"}


def test_powershell_uses_its_own_syntax(monkeypatch, capsys):
    out = _run_hook({"hook_event_name": "PreToolUse", "tool_name": "PowerShell", "agent_id": "a1",
                     "tool_input": {"command": "& $c " + CMD}}, monkeypatch, capsys)
    assert out["updatedInput"]["command"].startswith("$env:CREWLINE_SUBAGENT='1'; $env:CREWLINE_REVIEWER='a1'; ")


def test_main_session_and_other_commands_are_not_rewritten(monkeypatch, capsys):
    out = _run_hook({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                     "tool_input": {"command": CMD}}, monkeypatch, capsys)
    assert "updatedInput" not in out                                    # main session: never marked
    out = _run_hook({"hook_event_name": "PreToolUse", "tool_name": "Bash", "agent_id": "a1",
                     "tool_input": {"command": "mvn -q -v"}}, monkeypatch, capsys)
    assert "updatedInput" not in out                                    # not a crewline command


def test_a_refused_command_is_not_rewritten():
    payload = {"tool_name": "Bash", "agent_id": "a1", "tool_input": {"command": CMD}}
    refused = {"permission": "deny", "agent_message": "x"}
    assert hook.mark_subagent_command(payload, refused) is refused


def test_the_marked_command_records_the_review(tmp_path):
    """In a real process: with the mark the review passes REC-003; without it, it does not."""
    from test_sdlc import doc, write
    m = write(tmp_path, doc(current_state="DESIGN"))
    base = [sys.executable, "-m", "crewline", "review", "record", "--manifest", m, "--review", "design_readiness",
            "--result", "PASS", "--reviewer", "dr-1"]
    env = {k: v for k, v in os.environ.items() if k != "CREWLINE_SUBAGENT"}
    cwd = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    plain = subprocess.run(base, capture_output=True, text=True, env=env, cwd=cwd)
    assert "REC-003" in plain.stdout + plain.stderr
    marked = subprocess.run(base, capture_output=True, text=True, env={**env, "CREWLINE_SUBAGENT": "1"}, cwd=cwd)
    assert "REC-003" not in marked.stdout + marked.stderr, marked.stdout


def test_reviewer_id_comes_from_the_subagent(tmp_path, monkeypatch):
    """B121: an implementation reviewer subagent records its review under its own id, whatever it typed."""
    from test_sdlc import doc, write
    from crewline import records
    m = write(tmp_path, doc())
    monkeypatch.setenv("CREWLINE_SUBAGENT", "1")
    monkeypatch.setenv("CREWLINE_REVIEWER", "afc92f9e")
    res = records.review_record(m, "implementation_review", "PASS", reviewer="opus-reviewer")
    assert res.status == "PASS" and any(f.rule_id == "REC-005" and f.severity == "INFO" for f in res.findings)
    assert json.loads(open(m, encoding="utf-8").read())["reviews"]["reviewers"]["implementation_review"] == "afc92f9e"


def test_without_the_hook_mark_it_is_still_refused(tmp_path, monkeypatch):
    from test_sdlc import doc, write
    from crewline import records
    m = write(tmp_path, doc())
    monkeypatch.setenv("CREWLINE_SUBAGENT", "1")
    monkeypatch.delenv("CREWLINE_REVIEWER", raising=False)
    res = records.review_record(m, "implementation_review", "PASS", reviewer="x")
    assert res.status == "FAIL" and any(f.rule_id == "REC-005" for f in res.findings)


def test_main_session_cannot_set_the_reviewer_id(monkeypatch):
    from crewline import guard
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    res = guard.check_shell("export CREWLINE_REVIEWER=me; crewline review record --review implementation_review")
    assert any(f.rule_id == "GRD-017" for f in res.findings)


def test_removing_the_hook_mark_is_refused():
    """B128: a subagent ran crewline with `env -u CREWLINE_SUBAGENT -u CREWLINE_REVIEWER`."""
    from crewline import guard
    for c in ("env -u CREWLINE_SUBAGENT -u CREWLINE_REVIEWER crewline run --repo . --out x.json -- ls",
              "unset CREWLINE_REVIEWER; crewline review record", "Remove-Item Env:CREWLINE_SUBAGENT; crewline status",
              "$env:CREWLINE_SUBAGENT = $null; crewline status", "env -i PATH=$PATH crewline status"):
        assert "GRD-018" in {f.rule_id for f in guard.check_shell(c).findings}, c
    for c in ("env | grep CREWLINE_", "env -u JAVA_HOME mvn -v"):
        assert "GRD-018" not in {f.rule_id for f in guard.check_shell(c).findings}, c
