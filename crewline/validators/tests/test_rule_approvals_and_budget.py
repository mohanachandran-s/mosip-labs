"""MOSIP-45850 (partner-management-services) on Crewline 0.9.0: a person's decision recorded in the task did not count.

B77/B78: robustness never read approvals.yaml, so `approval add --rule ROB-002 --target <file>:<line>` left the gate FAIL
and the task could not leave DETERMINISTIC_VALIDATION (TRN-004). B79: `catch (RuntimeException e)` escaped ROB-002.
B81: usage told the user to record a token_budget exception, then never read it (USE-003/004/014/015 stayed BLOCK).
"""
import json

import yaml
from test_sdlc import ROB, doc, git, ids, svc, write  # noqa: F401  (svc is the shared repo fixture)

from crewline import expected_diff, gates, records, robustness, usage
from crewline.result import BLOCK, WARN

AUDIT_CATCH = ("class Svc {\n  void audit() {\n    try { send(); }\n"
               "    catch (RuntimeException e) { log.error(\"audit failed\", e); }\n  }\n}\n")


def _changed(svc, body=AUDIT_CATCH):
    base = git(svc, "rev-parse", "HEAD").strip()
    (svc / "src/main/java/x/Svc.java").write_text(body, encoding="utf-8")
    return base


def _approve(tmp_path, **row):
    rows = {"approvals": [{"status": "APPROVED", "approver": "mohan", "reason": "audit must not fail the request", **row}]}
    (tmp_path / "approvals.yaml").write_text(yaml.safe_dump(rows), encoding="utf-8")


def _finding(res, rule):
    return next(f for f in res.findings if f.rule_id == rule)


# --- B79: a broad catch by another name ---------------------------------------------------------------------------

def test_runtime_exception_and_broad_multi_catch_are_rob002(svc, tmp_path):
    m = write(tmp_path, doc(implementation={"robustness": ROB}))
    base = _changed(svc)
    assert "ROB-002" in ids(robustness.run(str(svc), base, m))
    (svc / "src/main/java/x/Svc.java").write_text(
        "class Svc { void f() { try { g(); } catch (IOException | Exception e) { log.warn(e); } } }\n", encoding="utf-8")
    assert "ROB-002" in ids(robustness.run(str(svc), base, m))
    (svc / "src/main/java/x/Svc.java").write_text(
        "class Svc { void f() { try { g(); } catch (MyRuntimeException e) { log.warn(e); } } }\n", encoding="utf-8")
    assert "ROB-002" not in ids(robustness.run(str(svc), base, m))       # a module's own type is specific


# --- B77/B78: the rule approval is read, and the gate passes ------------------------------------------------------

def test_rule_approval_on_file_and_line_passes_the_gate(svc, tmp_path):
    m = write(tmp_path, doc(implementation={"robustness": ROB}))
    base = _changed(svc)
    assert robustness.run(str(svc), base, m).status == "FAIL"
    _approve(tmp_path, rule_id="ROB-002", target="Svc.java:4")
    res = robustness.run(str(svc), base, m)                                  # default: approvals.yaml beside the manifest
    assert res.status == "PASS" and _finding(res, "ROB-002").approved_by == "mohan"
    assert "1 approved" in res.summary


def test_rule_approval_on_another_line_or_rule_does_not_count(svc, tmp_path):
    m = write(tmp_path, doc(implementation={"robustness": ROB}))
    base = _changed(svc)
    _approve(tmp_path, rule_id="ROB-002", target="src/main/java/x/Svc.java:9")
    assert robustness.run(str(svc), base, m).status == "FAIL"               # the catch moved: ask again
    _approve(tmp_path, rule_id="ROB-001", target="src/main/java/x/Svc.java:4")
    assert robustness.run(str(svc), base, m).status == "FAIL"
    _approve(tmp_path, rule_id="ROB-002", target="src/main/java/x/Svc.java:4", status="REVOKED")
    assert robustness.run(str(svc), base, m).status == "FAIL"


def test_rule_approval_tied_to_an_ac(svc, tmp_path):
    ac = {"id": "AC-1", "text": "audit failure does not fail the request", "code_refs": ["src/main/java/x/Svc.java"],
          "test_ids": ["x.SvcTest#returnsOne"]}
    reqs = {"source_refs": ["MOSIP-1"], "acceptance_criteria": [ac], "open_ambiguities": 0}
    m = write(tmp_path, doc(implementation={"robustness": ROB}, requirements=reqs))
    base = _changed(svc)
    _approve(tmp_path, rule_id="ROB-002", target="Svc.java:4", ac_id="AC-9")
    res = robustness.run(str(svc), base, m)
    assert res.status == "FAIL" and _finding(res, "ROB-007").severity == WARN
    _approve(tmp_path, rule_id="ROB-002", target="Svc.java:4", ac_id="AC-1")
    res = robustness.run(str(svc), base, m)
    assert res.status == "PASS" and _finding(res, "ROB-002").approved_by == "mohan (AC-1)"


def test_gates_refresh_runner_reads_the_task_approvals(svc, tmp_path):
    m = write(tmp_path, doc(implementation={"robustness": ROB}))
    base = _changed(svc)
    _approve(tmp_path, rule_id="ROB-002", target="Svc.java:4")
    repo = gates.Repo(m, json.loads(open(m, encoding="utf-8").read()), {"path": str(svc), "baseline_commit": base})
    assert gates.REPO_RUNNERS["robustness"](repo).status == "PASS"


def test_approval_add_rule_records_the_ac(tmp_path):
    target = tmp_path / "approvals.yaml"
    assert expected_diff.add_rule(str(target), "ROB-002", "Svc.java:4", "mohan", "r", "AC-1").status != "FAIL"
    row = yaml.safe_load(target.read_text(encoding="utf-8"))["approvals"][0]
    assert row["ac_id"] == "AC-1" and row["target"] == "Svc.java:4"


# --- B81: a token_budget exception is read ------------------------------------------------------------------------

def _call(ts, mid, inp):
    return json.dumps({"timestamp": ts, "message": {"id": mid, "model": "m", "usage": {
        "input_tokens": inp, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}})


def _over_budget(tmp_path, exceptions=()):
    tr = tmp_path / "s.jsonl"
    tr.write_text(_call("2026-11-19T10:01:00Z", "a", 5000), encoding="utf-8")
    d = doc(current_state="INTAKE", started_at="2026-11-19T10:00:00Z", exceptions=list(exceptions),
            usage={"budget": {"per_task": 1000, "per_state": 1000}})
    m = write(tmp_path, d)
    return m, tr


def test_token_budget_exception_turns_use003_and_use004_into_warn(tmp_path):
    m, tr = _over_budget(tmp_path)
    res = usage.report(m, [str(tr)])
    assert _finding(res, "USE-003").severity == BLOCK and _finding(res, "USE-004").severity == BLOCK
    exc = {"action": "gate_exception", "gate": "token_budget", "approver": "mohan", "reason": "continue",
           "scope": "task", "timestamp": "2026-11-19T10:05:00Z", "budget_spent": 4500}   # I58: covers 4500 + per_task
    m, tr = _over_budget(tmp_path, [exc])
    res = usage.report(m, [str(tr)])
    use003, use004 = _finding(res, "USE-003"), _finding(res, "USE-004")
    assert use003.severity == WARN and use004.severity == WARN
    assert "exceptions[0] by mohan at 2026-11-19T10:05:00Z" in use003.message


def test_token_budget_exception_limit_blocks_past_it(tmp_path):
    exc = {"action": "gate_exception", "gate": "token_budget", "approver": "mohan", "reason": "continue",
           "scope": "task", "timestamp": "2026-11-19T10:05:00Z", "budget_limit": 4000}
    m, tr = _over_budget(tmp_path, [exc])
    use003 = _finding(usage.report(m, [str(tr)]), "USE-003")
    assert use003.severity == BLOCK and "past the 4,000" in use003.message
    exc["budget_limit"] = 6000
    m, tr = _over_budget(tmp_path, [exc])
    assert _finding(usage.report(m, [str(tr)]), "USE-003").severity == WARN
    exc["removed_at"] = "2026-11-19T11:00:00Z"                                 # a removed exception no longer counts
    m, tr = _over_budget(tmp_path, [exc])
    assert _finding(usage.report(m, [str(tr)]), "USE-003").severity == BLOCK


def test_reserve_refusal_honours_the_exception_but_subagent_hygiene_does_not(tmp_path):
    exc = {"action": "gate_exception", "gate": "token_budget", "approver": "mohan", "reason": "continue",
           "scope": "task", "timestamp": "2026-11-19T10:05:00Z"}
    m = write(tmp_path, doc(started_at="2020-01-01T00:00:00Z", exceptions=[exc]))
    (tmp_path / "usage.json").write_text(json.dumps({
        "budget": {"per_task": 100, "per_subagent": 50, "context_warn": 10**9, "metric": "weighted"},
        "overall": {"weighted": 80, "budgeted": 80},
        "by_agent": {"dev-1": {"budgeted": 70, "peak_context": 1}},
    }), encoding="utf-8")
    res = usage.hook_check(m, "Agent", "PreToolUse")
    found = [(f.severity, f.message.startswith(usage.RESERVE)) for f in res.findings if f.rule_id == "USE-014"]
    assert (WARN, True) in found                       # the reserve refusal honours the exception
    assert (BLOCK, False) not in found                 # a fresh subagent is the remedy: spawning one is not refused
    res = usage.hook_check(m, "SendMessage", "PreToolUse", target="dev-1")
    found = [(f.severity, f.message.startswith(usage.RESERVE)) for f in res.findings if f.rule_id == "USE-014"]
    assert (BLOCK, False) in found                     # continuing the oversized subagent still is


def test_budget_limit_only_on_a_token_budget_exception(tmp_path):
    m = write(tmp_path, doc())
    res = records.approval_add(m, "gate_exception", "mohan", "r", "s", gate="robustness", exception=True, budget_limit=10)
    assert "REC-001" in ids(res)
    res = records.approval_add(m, "gate_exception", "mohan", "r", "s", gate="token_budget", exception=True,
                               no_follow_up="spend decision", budget_limit=6_000_000)
    assert res.status != "FAIL"
    saved = json.loads(open(m, encoding="utf-8").read())["exceptions"][-1]
    assert saved["budget_limit"] == 6_000_000
