"""I73: `--next` names who records a review gate (design_readiness), so the orchestrator does not read ADLC Framework's source."""
from adlc import manifest


def test_producer_for_design_readiness():
    hint = manifest._producer({"gate": "design_readiness", "eq": "PASS"})
    assert "solution-architect" in hint and "review record --review design_readiness" in hint and "`design`" in hint


def test_no_producer_for_command_gates():
    assert manifest._producer({"gate": "build", "eq": "PASS"}) == ""
    assert manifest._producer({"approval": "design"}) == ""
