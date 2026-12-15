"""B170: a test_change recorded before B165 kept an empty scope, and MAN-005 then blocked every transition with no
command to clear it. `approval remove --for <action>` lets a person retire incomplete records of that action only."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from adlc import manifest, records

OLD = {"action": "test_change", "approver": "mohan", "approver_type": "human", "reason": "two SpEL literals",
       "scope": "", "timestamp": "2026-12-08T12:53:46Z"}
GOOD = {"action": "test_change", "approver": "mohan", "approver_type": "human", "reason": "new test",
        "scope": "src/test/java/FooTest.java", "timestamp": "2026-12-09T10:00:00Z"}


def _doc(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))


def _man005(m):
    return [f for f in manifest.check(m).findings if f.rule_id == "MAN-005"]


def test_incomplete_record_blocks_and_names_the_command(tmp_path):
    m = write(tmp_path, doc(approvals=[dict(OLD), dict(GOOD)]))
    found = _man005(m)
    assert found and "missing scope" in found[0].message
    assert "approval remove --for test_change" in found[0].remediation


def test_retire_moves_only_the_incomplete_record(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc(approvals=[dict(OLD), dict(GOOD)]))
    res = records.approval_retire(m, "test_change", "mohan", "recorded before B165 with an empty scope")
    assert res.status == "PASS", res.to_text()
    d = _doc(m)
    assert d["approvals"] == [GOOD]
    gone = d["retired_approvals"][0]
    assert (gone["retired_by"], gone["retired_missing"], gone["reason"]) == ("mohan", ["scope"], "two SpEL literals")
    assert not _man005(m)
    assert manifest.manifest_tampered(m) == ""


def test_a_complete_approval_is_never_retired(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc(approvals=[dict(GOOD)]))
    res = records.approval_retire(m, "test_change", "mohan", "try")
    assert res.status == "FAIL"
    assert _doc(m)["approvals"] == [GOOD]


def test_other_actions_are_untouched_and_agents_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    other = dict(OLD, action="commit_pr")
    m = write(tmp_path, doc(approvals=[dict(OLD), other]))
    assert records.approval_retire(m, "test_change", "software-developer", "x").status == "FAIL"
    assert records.approval_retire(m, "test_change", "mohan", "x").status == "PASS"
    assert _doc(m)["approvals"] == [other]
    assert _man005(m), "the incomplete commit_pr record still blocks"


def _acs():
    return {"source_refs": [], "open_ambiguities": 0, "acceptance_criteria": [
        {"id": "AC-6", "text": "WHEN the suite runs THE SYSTEM SHALL pass"},
        {"id": "AC-7", "text": "WHEN rolled back THE SYSTEM SHALL redeploy the PMS image"}]}


def test_ac_remove_moves_the_criterion_out_of_every_gate(tmp_path, monkeypatch):
    """I96: a design change dropped AC-7, and `ac` could only add, amend or import."""
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc(requirements=_acs()))
    res = records.ac_remove(m, "AC-7", "mohan", "no standalone PMS after the move")
    assert res.status == "PASS", res.to_text()
    req = _doc(m)["requirements"]
    assert [a["id"] for a in req["acceptance_criteria"]] == ["AC-6"]
    assert (req["retired_criteria"][0]["id"], req["retired_criteria"][0]["removed_by"]) == ("AC-7", "mohan")


def test_ac_remove_needs_a_person_and_a_real_id(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc(requirements=_acs()))
    assert records.ac_remove(m, "AC-7", "software-developer", "x").status == "FAIL"
    assert records.ac_remove(m, "AC-7", "mohan", "").status == "FAIL"
    assert records.ac_remove(m, "AC-9", "mohan", "x").status == "FAIL"
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    assert records.ac_remove(m, "AC-7", "mohan", "x").status == "FAIL"
    assert len(_doc(m)["requirements"]["acceptance_criteria"]) == 2


EXC_OLD = {"action": "gate_exception", "gate": "token_budget", "budget_limit": 12000000, "approver": "mohan",
           "approver_type": "human", "reason": "batch B overrun", "scope": "", "timestamp": "2026-12-15T03:58:44Z"}
EXC_GOOD = {"action": "gate_exception", "gate": "token_budget", "budget_limit": 12000000, "approver": "mohan",
            "approver_type": "human", "reason": "impact", "scope": "token budget", "timestamp": "2026-12-14T12:49:44Z"}


def test_an_incomplete_exception_is_named_and_can_be_retired(tmp_path, monkeypatch):
    """B188: a token_budget exception recorded through an older CLI had no scope; MAN-005 blocked every transition and
    named no command, and `approval remove --for gate_exception` looked only at approvals."""
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc(exceptions=[dict(EXC_GOOD), dict(EXC_OLD)]))
    found = _man005(m)
    assert found and found[0].message.startswith("exception for gate_exception on token_budget missing scope")
    assert "approval remove --for gate_exception" in found[0].remediation
    res = records.approval_retire(m, "gate_exception", "mohan", "recorded by the 0.10 CLI without scope")
    assert res.status == "PASS", res.to_text()
    d = _doc(m)
    assert d["exceptions"] == [EXC_GOOD]
    assert d["retired_exceptions"][0]["retired_missing"] == ["scope"]
    assert not _man005(m)
    assert manifest.manifest_tampered(m) == ""
    from adlc import usage
    assert usage.budget_exception(d)["budget_limit"] == 12000000            # the complete raise still applies
    assert records.approval_retire(m, "gate_exception", "mohan", "again").status == "FAIL"   # complete ones stay
