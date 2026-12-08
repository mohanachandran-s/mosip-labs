"""B156: `approval add --exception --gate g` without `--for` failed with "'' is not a workflow approval"; an exception is
a gate_exception, so --for is implied and --scope defaults to the gate. B157: `decision add` after `decision reopen`
left status "reopened" although the person had decided again."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from crewline import records


def _doc(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))


def test_exception_implies_gate_exception_and_scope(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    res = records.approval_add(m, "", "mohan", "L3 needs more", "", "token_budget", True,
                               no_follow_up="budget raise only", budget_limit=6_000_000)
    assert res.status == "PASS", res.to_text()
    rec = _doc(m)["exceptions"][-1]
    assert (rec["action"], rec["scope"], rec["gate"], rec["budget_limit"]) == \
        ("gate_exception", "token_budget", "token_budget", 6_000_000)


def test_missing_for_on_an_approval_names_the_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    res = records.approval_add(m, "", "mohan", "ok", "x")
    assert res.status == "FAIL"
    assert "--for" in res.findings[0].message


def test_decision_add_after_reopen_is_open_again(tmp_path):
    m = write(tmp_path, doc())
    records.decision_add(m, "scheduler", "1 replica, plus design detail", "mohan", "chat")
    records.decision_add(m, "scheduler", "reopened", "mohan", "chat", reopen=True)
    assert _doc(m)["decisions"][0]["status"] == "reopened"
    records.decision_add(m, "scheduler", "1 replica; no lock", "mohan", "chat")
    row = _doc(m)["decisions"][0]
    assert (row["status"], row["value"]) == ("open", "1 replica; no lock")
