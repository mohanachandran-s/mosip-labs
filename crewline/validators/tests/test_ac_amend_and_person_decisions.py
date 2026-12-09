"""I68: `ac amend` restates an AC the person changed, keeping the old text. I72: `decision add/reopen` and `ac amend`
record a person's decision, so the hook asks them to Allow the exact command (APR-003)."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from crewline import guard, records

AC9 = "WHEN the merged service starts THE SYSTEM SHALL be ready within 1.1x the admin startup time"
NEW = "WHEN the merged service starts THE SYSTEM SHALL be ready within 1.1x the sum of admin and PMS startup times"


def _acs(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))["requirements"]["acceptance_criteria"]


def test_amend_keeps_history(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    assert records.ac_add(m, "AC-9", AC9).status == "PASS"
    res = records.ac_amend(m, "AC-9", NEW, "mohan", "one JVM cannot match admin-only startup")
    assert res.status == "PASS", res.to_text()
    row = next(a for a in _acs(m) if a["id"] == "AC-9")
    assert row["text"] == NEW and row["amended"][0]["text"] == AC9 and row["amended"][0]["by"] == "mohan"


def test_amend_refuses_agent_unknown_id_and_missing_reason(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    records.ac_add(m, "AC-9", AC9)
    assert records.ac_amend(m, "AC-99", NEW, "mohan", "r").status == "FAIL"
    assert records.ac_amend(m, "AC-9", NEW, "mohan", "").status == "FAIL"
    monkeypatch.setenv("CREWLINE_SUBAGENT", "1")
    assert records.ac_amend(m, "AC-9", NEW, "mohan", "r").status == "FAIL"


def test_person_decision_covers_decision_and_ac_amend():
    assert guard.person_decision('crewline decision add --key scheduler --value "1" --by mohan') == "decision add/reopen"
    assert guard.person_decision("crewline decision reopen --key x --value y --by mohan") == "decision add/reopen"
    assert guard.person_decision('crewline ac amend --ac AC-9 --text "t" --by mohan --reason r') == "ac amend"
    assert guard.person_decision('crewline ac add --ac AC-9 --text "t"') == ""
