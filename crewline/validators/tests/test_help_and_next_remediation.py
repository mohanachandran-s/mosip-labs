"""I77: `crewline approval add --help` records nothing, so the hook does not ask for an Allow. I78: `--next` says how to
clear a missing approval and a blocking finding (MAN-018), so the orchestrator does not read Crewline's source."""
from __future__ import annotations

from crewline import guard, manifest


def test_help_is_not_a_person_decision():
    assert guard.person_decision("crewline approval add --help 2>&1 | sed -n 1,45p") == ""
    assert guard.person_decision("crewline decision add -h") == ""
    assert guard.person_decision("crewline approval add --for design --approver m --reason r --scope s") == "approval add"
    assert guard.person_decision("crewline approval add --help; crewline approval add --for x --approver m") == "approval add"


def test_missing_approval_names_the_command():
    hint = manifest._approval_hint({"approval": "base_branch"})
    assert "crewline approval add --for base_branch" in hint and "existing PR" in hint
    assert manifest._approval_hint({"gate": "build"}) == ""


def test_gates_refresh_names_the_command_that_stamps_a_gate():
    """I79: repo_ready comes from `crewline branch`, not "no single command"."""
    from crewline import gates
    assert "crewline branch" in gates._who("repo_ready")
    assert "crewline crewline" not in gates._who("reproduction")
