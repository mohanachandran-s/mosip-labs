"""Stop the loops (I55, I56, B98, B100, S53) without lowering a gate.

PASS_WITH_LIMITATIONS: a review that found only MINOR problems, each fixed or accepted by a person as a known limitation
with a follow-up. A MAJOR finding, an open one, or one no person accepted keeps the review at FINDINGS.
Loop detector: the second return to a state warns with the stop rule; the third needs a person's decision (LOOP-002).
Walk: one command moves along the default path, every state checked as if typed (TRN-008 when not on the path).
Decide: one decision file, previewed on a copy, recorded all or nothing, only by a person.
Defer: gates moved to a later task, which must PASS them itself (DEF-001).
"""
import json
from pathlib import Path

import yaml
from test_sdlc import doc, ids, write  # noqa: F401

from crewline import decide, manifest, records
from crewline.result import BLOCK, WARN, Result


def _findings(tmp_path, rows):
    f = tmp_path / "findings.json"
    f.write_text(json.dumps(rows), encoding="utf-8")
    return str(f)


def _task(tmp_path, **over):
    d = doc(current_state="FRESH_CONTEXT_REVIEW", **over)
    d["reviews"] = {"implementation_review": "PASS", "fresh_context_review": "NOT_STARTED"}
    return write(tmp_path, d)


# --- B100: PASS_WITH_LIMITATIONS -------------------------------------------------------------------------------------

def test_accepted_minor_findings_with_a_persons_limitation_pass(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = _task(tmp_path)
    assert records.limitation_add(m, "KL-1", "stub answers health", None, "MOSIP-2", None, "Mohan").status == "PASS"
    rows = [{"id": "F-1", "severity": "MINOR", "status": "accepted", "limitation": "KL-1"},
            {"id": "F-2", "severity": "MAJOR", "status": "fixed"}]
    assert records.review_findings(m, "fresh_context_review", _findings(tmp_path, rows)).status == "PASS"
    res = records.review_record(m, "fresh_context_review", "PASS_WITH_LIMITATIONS", "fresh-1")
    assert res.status == "PASS", res.to_text()
    d = json.loads(Path(m).read_text(encoding="utf-8"))
    assert d["reviews"]["fresh_context_review"] == "PASS_WITH_LIMITATIONS"
    ok, _ = manifest.Ctx(d).holds({"path": "reviews.fresh_context_review", "in": ["PASS", "PASS_WITH_LIMITATIONS"]})
    assert ok


def _refused(tmp_path, rows, lim_by="Mohan", follow_up="MOSIP-2"):
    m = _task(tmp_path)
    records.limitation_add(m, "KL-1", "t", None, follow_up, None if follow_up else None, lim_by)
    records.review_findings(m, "fresh_context_review", _findings(tmp_path, rows))
    res = records.review_record(m, "fresh_context_review", "PASS_WITH_LIMITATIONS", "fresh-1")
    assert res.status == "FAIL" and "REC-006" in ids(res)
    assert json.loads(Path(m).read_text(encoding="utf-8"))["reviews"]["fresh_context_review"] == "NOT_STARTED"
    return res


def test_a_major_finding_cannot_be_accepted(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    res = _refused(tmp_path, [{"id": "F-1", "severity": "MAJOR", "status": "accepted", "limitation": "KL-1"}])
    assert "only MINOR" in res.to_text()


def test_an_open_finding_or_one_without_a_limitation_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    for sub, row in (("a", {"id": "F-1", "severity": "MINOR", "status": "open"}),
                     ("b", {"id": "F-1", "severity": "MINOR", "status": "accepted"})):
        (tmp_path / sub).mkdir()
        _refused(tmp_path / sub, [row])


def test_a_limitation_no_person_accepted_does_not_count(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    _refused(tmp_path, [{"id": "F-1", "severity": "MINOR", "status": "accepted", "limitation": "KL-1"}], lim_by=None)


def test_an_agent_cannot_accept_a_limitation(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = _task(tmp_path)
    assert "MAN-010" in ids(records.limitation_add(m, "KL-1", "t", None, "MOSIP-2", None, "code-reviewer"))
    monkeypatch.setenv("CREWLINE_SUBAGENT", "1")
    assert "MAN-010" in ids(records.limitation_add(m, "KL-1", "t", None, "MOSIP-2", None, "Mohan"))


def test_all_fixed_is_plain_pass(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    _refused(tmp_path, [{"id": "F-1", "severity": "MINOR", "status": "fixed"}])


# --- loop detector -----------------------------------------------------------------------------------------------

def _history(n_returns):
    h = []
    for _ in range(n_returns):
        h += [{"from": "IMPLEMENTATION", "to": "DETERMINISTIC_VALIDATION"},
              {"from": "IMPLEMENTATION_REVIEW", "to": "IMPLEMENTATION"}]
    return h


def test_second_return_warns_third_needs_a_person(tmp_path):
    d = doc(current_state="IMPLEMENTATION_REVIEW")
    d["state_history"] = _history(1)
    r = Result("t")
    manifest._loop_check(d, "IMPLEMENTATION_REVIEW", "IMPLEMENTATION", r)
    assert [f.rule_id for f in r.findings] == ["LOOP-001"] and r.findings[0].severity == WARN
    d["state_history"] = _history(2)
    r = Result("t")
    manifest._loop_check(d, "IMPLEMENTATION_REVIEW", "IMPLEMENTATION", r)
    assert r.findings[0].rule_id == "LOOP-002" and r.findings[0].severity == BLOCK
    d["decisions"] = [{"key": "loop.IMPLEMENTATION.3", "value": "one more: a MAJOR is open", "by": "Mohan"}]
    r = Result("t")
    manifest._loop_check(d, "IMPLEMENTATION_REVIEW", "IMPLEMENTATION", r)
    assert r.findings[0].rule_id == "LOOP-001"


def test_forward_moves_and_triage_repairs_are_not_loops():
    d = doc(current_state="FAILURE_TRIAGE")
    d["state_history"] = [{"from": "FAILURE_TRIAGE", "to": "IMPLEMENTATION"}] * 5
    assert manifest.loop_rounds(d, "FAILURE_TRIAGE", "IMPLEMENTATION") == 0      # bounded by repair.attempt_count
    assert manifest.loop_rounds(d, "IMPLEMENTATION", "DETERMINISTIC_VALIDATION") == 0


def test_the_loop_block_stops_a_real_move(tmp_path, monkeypatch):
    d = doc(current_state="IMPLEMENTATION_REVIEW")
    d["state_history"] = _history(2)
    m = write(tmp_path, d)
    monkeypatch.setattr(manifest, "transition", lambda p, s: Result("manifest-transition").finish())
    res = manifest.apply(m, "IMPLEMENTATION", note="review findings")
    assert res.status == "FAIL" and "LOOP-002" in ids(res)
    assert json.loads(Path(m).read_text(encoding="utf-8"))["current_state"] == "IMPLEMENTATION_REVIEW"


# --- B98: walk ---------------------------------------------------------------------------------------------------

def test_walk_applies_each_state_on_the_default_path_and_stops_at_a_refusal(tmp_path, monkeypatch):
    d = doc(current_state="IMPLEMENTATION")
    m = write(tmp_path, d)
    seen = []

    def fake_apply(path, state, note=""):
        seen.append(state)
        r = Result("manifest-transition")
        if state == "UNIT_INTEGRATION_TEST":
            r.add("TRN-002", BLOCK, "guard not met")
        return r.finish()
    monkeypatch.setattr(manifest, "apply", fake_apply)
    res = manifest.walk(m, "IMPLEMENTATION_REVIEW")
    assert seen == ["DETERMINISTIC_VALIDATION", "UNIT_INTEGRATION_TEST"]
    assert res.status == "FAIL" and "stopped at UNIT_INTEGRATION_TEST" in res.summary


def test_walk_refuses_a_state_not_on_the_default_path(tmp_path):
    m = write(tmp_path, doc(current_state="IMPLEMENTATION_REVIEW"))
    assert "TRN-008" in ids(manifest.walk(m, "IMPLEMENTATION"))


# --- S53: decide -------------------------------------------------------------------------------------------------

def _decision(tmp_path, **extra):
    data = {"by": "Mohan", "source": "chat 2026-12-03",
            "limitations": [{"id": "KL-1", "text": "stub answers health", "follow_up": "MOSIP-2"}],
            "decisions": [{"key": "F-5", "value": "accepted under the deterministic_validation exception"}]}
    data.update(extra)
    f = tmp_path / "decision.yaml"
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(f)


def test_decide_previews_without_writing_then_applies(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    before = Path(m).read_bytes()
    pre = decide.run(m, _decision(tmp_path))
    assert pre.status == "PASS" and "preview" in pre.summary and Path(m).read_bytes() == before
    assert {f.rule_id for f in pre.findings} == {"DEC-003"}
    done = decide.run(m, _decision(tmp_path), apply=True)
    assert done.status == "PASS", done.to_text()
    d = json.loads(Path(m).read_text(encoding="utf-8"))
    assert d["known_limitations"][0]["accepted_by"] == "Mohan" and d["decisions"][0]["key"] == "F-5"


def test_decide_writes_nothing_when_one_record_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    before = Path(m).read_bytes()
    bad = _decision(tmp_path, approvals=[{"for": "not_an_action", "reason": "r"}])
    res = decide.run(m, bad, apply=True)
    assert res.status == "FAIL" and "DEC-002" in ids(res) and Path(m).read_bytes() == before


def test_decide_only_by_a_person(tmp_path, monkeypatch):
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    monkeypatch.setenv("CREWLINE_SUBAGENT", "1")
    assert "APR-003" in ids(decide.run(m, _decision(tmp_path), apply=True))


# --- defer + DEF-001 ---------------------------------------------------------------------------------------------

def test_a_deferred_gate_must_pass_in_the_task_it_was_deferred_to(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    root = tmp_path / "tasks"
    (root / "T3").mkdir(parents=True)
    (root / "T2").mkdir()
    t3 = write(root / "T3", doc(task_id="T3"))
    t2d = doc(task_id="T2")
    t2d["gates"] = [{"gate": "build", "status": "FAIL"}]
    t2 = write(root / "T2", t2d)
    assert records.defer_gates(t3, ["build"], "T2", "Mohan", "one run at the end of T2").status == "PASS"
    e = json.loads(Path(t3).read_text(encoding="utf-8"))["exceptions"][0]
    assert e["deferred_to"] == "T2" and e["follow_up"] == "T2" and e["gate"] == "build"

    def check(d):
        r = Result("t")
        manifest._deferred_here(t2, d, r)
        return r
    assert "DEF-001" in ids(check(t2d))                                           # FAIL in T2
    t2d["gates"] = [{"gate": "build", "status": "PASS"}]
    assert not check(t2d).findings                                                 # T2 ran it: closed
    t2d["exceptions"] = [{"gate": "build", "approver": "Mohan", "reason": "r", "timestamp": "t", "action": "gate_exception"}]
    assert "DEF-001" in ids(check(t2d))                                            # excepted again: refused


def test_never_waivable_gates_cannot_be_deferred(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc(task_id="T3"))
    assert "REC-006" in ids(records.defer_gates(m, ["secrets"], "T2", "Mohan", "r"))
    assert "MAN-010" in ids(records.defer_gates(m, ["build"], "T2", "software-developer", "r"))


# --- evidence keyed to inputs, pre-flight, kept-report counts ------------------------------------------------------

import sys  # noqa: E402

from test_sdlc import commit_all, git  # noqa: E402

from crewline import evidence  # noqa: E402


def _repo(tmp_path):
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    git(r, "init", "-q")
    (r / "src" / "A.java").write_text("class A {}\n", encoding="utf-8")
    (r / "README.md").write_text("# r\n", encoding="utf-8")
    commit_all(r, "base")
    return r


def _ok(tmp_path, r, name="unit.json"):
    out = tmp_path / "task" / "evidence" / name
    res = evidence.capture(str(r), str(out), [sys.executable, "-c", "print('ok')"])
    assert res.status == "PASS", res.to_text()
    return str(out)


def test_a_docs_only_change_keeps_the_record_valid(tmp_path):
    r = _repo(tmp_path)
    rec = _ok(tmp_path, r)
    (r / "README.md").write_text("# r\nmore\n", encoding="utf-8")
    commit_all(r, "docs")
    res = evidence.run(rec, str(r))
    assert res.status == "PASS" and "EVD-019" in ids(res) and "EVD-002" not in ids(res)
    (r / "src" / "A.java").write_text("class A { int x; }\n", encoding="utf-8")
    res = evidence.run(rec, str(r))
    assert "EVD-002" in ids(res)                                                    # an input changed: stale


def test_a_record_without_dirty_paths_stays_strict(tmp_path):
    r = _repo(tmp_path)
    rec = _ok(tmp_path, r)
    d = json.loads(Path(rec).read_text(encoding="utf-8"))
    d.pop("dirty_paths")
    Path(rec).write_text(json.dumps(d), encoding="utf-8")
    (r / "README.md").write_text("# changed\n", encoding="utf-8")
    assert "EVD-002" in ids(evidence.run(rec, str(r)))


def test_a_reverted_code_file_is_still_a_change(tmp_path):
    r = _repo(tmp_path)
    (r / "src" / "A.java").write_text("class A { int tested; }\n", encoding="utf-8")   # tested while dirty
    rec = _ok(tmp_path, r)
    git(r, "checkout", "--", "src/A.java")                                          # then reverted
    assert "EVD-002" in ids(evidence.run(rec, str(r)))


def test_system_run_preflight_refuses_a_record_the_gate_cannot_find(tmp_path):
    r = _repo(tmp_path)
    task = tmp_path / "task"
    (task / "evidence").mkdir(parents=True)
    (task / "task-manifest.json").write_text(json.dumps(doc()), encoding="utf-8")
    res = evidence.capture(str(r), str(task / "evidence" / "api-run.json"),
                           [sys.executable, "-c", "print('should not run')"], kind="system")
    assert res.status == "FAIL" and "EVD-020" in ids(res)
    assert not (task / "evidence" / "api-run.log").exists()                        # nothing started


def test_system_counts_come_from_the_report_the_run_wrote(tmp_path):
    r = _repo(tmp_path)
    script = ("import pathlib;p=pathlib.Path('testng-report');p.mkdir(exist_ok=True);"
              "(p/'testng-results.xml').write_text('<testng-results total=\"12\" passed=\"12\" failed=\"0\" skipped=\"0\">"
              "</testng-results>')")
    out = tmp_path / "evidence" / "system-tests.json"
    res = evidence.capture(str(r), str(out), [sys.executable, "-c", script], kind="system")
    assert "EVD-012" not in ids(res), res.to_text()
    assert json.loads(out.read_text(encoding="utf-8"))["cases"]["total"] == 12


def test_status_shows_deferrals_both_ways_and_returns(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    root = tmp_path / "tasks"
    (root / "T3").mkdir(parents=True)
    (root / "T2").mkdir()
    t3d = doc(task_id="T3", current_state="IMPLEMENTATION")
    t3d["state_history"] = [{"from": "IMPLEMENTATION_REVIEW", "to": "IMPLEMENTATION", "note": "R1", "at": "2026-12-03T09:48:00Z"}]
    t3 = write(root / "T3", t3d)
    t2 = write(root / "T2", doc(task_id="T2"))
    records.defer_gates(t3, ["build", "system_tests"], "T2", "Mohan", "one run at the end of T2")
    s3 = records.status(t3).to_text()
    assert "deferred to T2: build, system_tests" in s3 and "returns so far: IMPLEMENTATION 1" in s3
    s2 = records.status(t2).to_text()
    assert "deferred here" in s2 and "build from T3" in s2


# --- B101: scans skip the task workspace and nested checkouts; rule approvals at COMMIT_PR --------------------------

from crewline import expected_diff, practice  # noqa: E402
from crewline.result import Finding  # noqa: E402


def test_scans_skip_the_task_workspace_and_nested_checkouts(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.properties").write_text("x=1\n", encoding="utf-8")
    other = tmp_path / ".crewline-work" / "worktrees" / "T1" / "src"
    other.mkdir(parents=True)
    (other / "b.properties").write_text("y=1\n", encoding="utf-8")
    nested = tmp_path / "copy"
    (nested / ".git").mkdir(parents=True)
    (nested / "c.properties").write_text("z=1\n", encoding="utf-8")
    names = {p.name for p in practice.walk(tmp_path, (".properties",))}
    assert names == {"a.properties"}


def test_a_person_can_approve_a_commit_pr_scan_finding(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    f1 = Finding("PKG-001", BLOCK, "local-dev-setup/deps/docker-compose.yml: credential PGPASSWORD is in a packaged file")
    f2 = Finding("PKG-001", BLOCK, "partner/src/main/resources/application.properties: credential x is in a packaged file")
    f3 = Finding("ACT-001", BLOCK, "local-dev-setup/deps/mosip-config/a.properties: actuator exposure")
    assert manifest._rule_approved(m, [f1, f2, f3]) and not any(f.approved_by for f in (f1, f2, f3))
    res = expected_diff.add_rule(str(tmp_path / "approvals.yaml"), "PKG-001", "local-dev-setup/**", "Mohan",
                                 "local-only dummy values, never packaged")
    assert res.status == "PASS"
    manifest._rule_approved(m, [f1, f2, f3])
    assert f1.approved_by == "Mohan" and not f2.approved_by and not f3.approved_by   # same rule, other path; other rule
    assert "MAN-010" in ids(expected_diff.add_rule(str(tmp_path / "approvals.yaml"), "PKG-001", "x", "code-reviewer", "r"))


def test_decide_records_rule_approvals(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    f = tmp_path / "d.yaml"
    f.write_text(yaml.safe_dump({"by": "Mohan", "rules": [{"rule": "ACT-001", "target": "local-dev-setup/**",
                                                           "reason": "local stack only"}]}), encoding="utf-8")
    assert decide.run(m, str(f)).status == "PASS" and not (tmp_path / "tasks" / "T" / "approvals.yaml").exists()
    assert decide.run(m, str(f), apply=True).status == "PASS"
    rows = yaml.safe_load((tmp_path / "tasks" / "T" / "approvals.yaml").read_text(encoding="utf-8"))["approvals"]
    assert rows[0]["rule_id"] == "ACT-001" and rows[0]["approver"] == "Mohan"


def test_fix_proof_only_for_fixed_findings_and_a_person_may_approve_its_absence(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    d = doc()
    d["reviews"]["findings"] = {"fresh_context_review": [{"id": "F-1", "severity": "MINOR", "status": "accepted"}]}
    m = write(tmp_path, d)
    r = Result("t")
    manifest._fix_proof(m, d, r)
    assert not r.findings                                                          # accepted, not fixed: no proof
    d["reviews"]["findings"]["implementation_review"] = [{"id": "R1-1", "severity": "MAJOR", "status": "fixed"}]
    r = Result("t")
    manifest._fix_proof(m, d, r)
    assert r.findings[0].rule_id == "FIX-001" and not r.findings[0].approved_by and "R1-1" in r.findings[0].message
    expected_diff.add_rule(str(tmp_path / "approvals.yaml"), "FIX-001", "evidence/fix-proof.json", "Mohan",
                           "script untracked before the fix; verified by r1-report-parse.json and review 2")
    r = Result("t")
    manifest._fix_proof(m, d, r)
    assert r.findings[0].approved_by == "Mohan" and r.finish().status == "PASS"
