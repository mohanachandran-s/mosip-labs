"""I169-I172: the round's discussion is not work; a closed list drafts the plan; a repair after PR_CLOSEOUT has its own
allowance and can carry its rig records with the person's line."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from adlc import manifest, review_round, usage
from adlc.result import Result


def _call(ts, mid, inp):
    return json.dumps({"timestamp": ts, "message": {"id": mid, "model": "m", "usage": {
        "input_tokens": inp, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}})


def _f(res, rid):
    return next((f for f in res.findings if f.rule_id == rid), None)


def test_a_round_discussion_does_not_spend_the_work_budget(tmp_path):
    tr = tmp_path / "s.jsonl"
    tr.write_text(_call("2026-12-23T05:30:00Z", "a", 5000) + "\n", encoding="utf-8")
    d = doc(task_type="review-round", current_state="INTAKE", started_at="2026-12-23T05:00:00Z",
            usage={"budget": {"per_task": 1000, "per_state": 100000}},
            review_round={"comments": [{"id": "C1", "summary": "x", "class": "local", "status": "open",
                                        "decision": "agreed", "fix": "y"}]})
    m = write(tmp_path, d)
    assert _f(usage.report(m, [str(tr)]), "USE-003") is None                    # still discussing: the person's time
    d["review_round"]["intake_closed_at"] = "2026-12-23T05:10:00Z"               # closed before the call: work
    d["review_round"]["intake_closed_by"] = "Mohanachandran S"
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    assert _f(usage.report(m, [str(tr)]), "USE-003").severity == "BLOCK"


def test_a_repair_after_pr_closeout_has_its_own_allowance(tmp_path):
    tr = tmp_path / "s.jsonl"
    tr.write_text(_call("2026-12-23T05:30:00Z", "a", 900) + "\n" + _call("2026-12-23T08:50:00Z", "b", 600) + "\n",
                  encoding="utf-8")
    hist = [{"from": "QUALITY_GATE", "to": "COMMIT_PR", "at": "2026-12-23T06:00:00Z"},
            {"from": "COMMIT_PR", "to": "PR_CLOSEOUT", "at": "2026-12-23T06:10:00Z"},
            {"from": "PR_CLOSEOUT", "to": "FAILURE_TRIAGE", "at": "2026-12-23T08:45:00Z"},
            {"from": "FAILURE_TRIAGE", "to": "IMPLEMENTATION", "at": "2026-12-23T08:46:00Z"}]
    d = doc(current_state="IMPLEMENTATION", started_at="2026-12-23T05:00:00Z", state_history=hist,
            usage={"budget": {"per_task": 1000, "per_state": 100000, "per_repair": 500}})
    m = write(tmp_path, d)
    res = usage.report(m, [str(tr)])
    assert _f(res, "USE-003") is None                                             # 900 before the repair: under 1000
    assert _f(res, "USE-022").severity == "BLOCK"                                 # 600 in the repair: over 500
    d["usage"]["budget"]["per_repair"] = 5000
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    assert _f(usage.report(m, [str(tr)]), "USE-022") is None


def test_stale_rig_gates_in_a_repair_print_the_carry_line(tmp_path):
    hist = [{"from": "PR_CLOSEOUT", "to": "FAILURE_TRIAGE", "at": "2026-12-23T08:45:00Z"},
            {"from": "FAILURE_TRIAGE", "to": "IMPLEMENTATION", "at": "2026-12-23T08:46:00Z"}]
    d = doc(task_id="ARCH", task_type="refactor", current_state="QUALITY_GATE", state_history=hist,
            gates=[{"gate": "system_tests", "status": "FAIL"}])
    m = write(tmp_path, d)
    res = manifest.transition(m, "COMMIT_PR")
    f = next(f for f in res.findings if f.rule_id == "MAN-012" and "system_tests" in f.message)
    assert "--gate system_tests" in (f.remediation or "") and "carried across the repair" in f.remediation
    d["state_history"] = []                                                        # not a repair: no carry line
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    f = next(f for f in manifest.transition(m, "COMMIT_PR").findings
             if f.rule_id == "MAN-012" and "system_tests" in f.message)
    assert "carried" not in (f.remediation or "")


def test_the_closed_list_drafts_the_plan(tmp_path):
    m = write(tmp_path, doc(task_type="review-round", current_state="IMPLEMENTATION_PLAN"))
    review_round.add(m, "C1", "keep .adlc local", "local", files=[".adlc/README.md"])
    review_round.decide(m, "C1", "agreed", "ADLC files are local", "git rm --cached .adlc")
    review_round.add(m, "C8", "one health check", "behaviour")
    review_round.decide(m, "C8", "agreed", "one app", "delete ModuleActuatorAliasFilter")
    review_round.add(m, "C5", "config files", "design")
    review_round.decide(m, "C5", "deferred", "separate files", follow_up="CONFIG-SPLIT")
    assert review_round.write_plan(m).status == "FAIL"                             # not closed yet
    review_round.close(m, "Mohanachandran S", "done")
    assert review_round.write_plan(m).status != "FAIL"
    text = (Path(m).parent / "packets/IMPLEMENTATION_PLAN.md").read_text(encoding="utf-8")
    assert "Batch 1" in text and "C1" in text and "Batch 3" in text and "C8" in text
    assert "C5: deferred to CONFIG-SPLIT" in text and "rigs run once" in text
    res = Result("t")
    from adlc import packets
    packets._plan_test_cadence(m, res)
    assert not any(f.rule_id == "PLN-001" for f in res.findings)                  # no full run per batch


def test_a_security_repair_is_told_about_the_smoke_with_the_carry_line(tmp_path, monkeypatch):
    hist = [{"from": "PR_CLOSEOUT", "to": "FAILURE_TRIAGE", "at": "2026-12-23T08:45:00Z"}]
    d = doc(task_id="ARCH", task_type="refactor", current_state="QUALITY_GATE", state_history=hist,
            gates=[{"gate": "system_tests", "status": "FAIL"}])
    m = write(tmp_path, d)
    monkeypatch.setattr(manifest, "touches_security", lambda _d: True)
    f = next(f for f in manifest.transition(m, "COMMIT_PR").findings
             if f.rule_id == "MAN-012" and "system_tests" in f.message)
    assert "role smoke (MAN-024)" in f.remediation and "--expect 401" in f.remediation
    (Path(m).parent / "evidence").mkdir(exist_ok=True)
    (Path(m).parent / "evidence/smoke.json").write_text(json.dumps({"command": "s", "exit_code": 0,
                                                                     "expects": ["401", "403"]}), encoding="utf-8")
    f = next(f for f in manifest.transition(m, "COMMIT_PR").findings
             if f.rule_id == "MAN-012" and "system_tests" in f.message)
    assert "MAN-024" not in f.remediation                                        # the smoke is already there
    monkeypatch.setattr(manifest, "touches_security", lambda _d: False)
    (Path(m).parent / "evidence/smoke.json").unlink()
    f = next(f for f in manifest.transition(m, "COMMIT_PR").findings
             if f.rule_id == "MAN-012" and "system_tests" in f.message)
    assert "MAN-024" not in f.remediation                                        # nothing security-related
