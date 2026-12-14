"""B149/B150/I63/I64: a service consolidation proves at least what a refactor proves, decides its clashes at DESIGN,
keeps its analyses as evidence, and runs locally with mocks when the person's local_run decision asks for it."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import commit_all, doc, git, ids, write

from adlc import capabilities, manifest, systest
from adlc.result import Result

TIERS = ["L0", "L1", "L2", "L3"]


def _decisions(*skip):
    return [{"key": k, "value": "decided", "by": "mohan", "source": "user", "status": "open"}
            for k in capabilities.CHECKLIST if k not in skip]


def test_no_template_requires_less_than_a_lower_tier_template_of_the_same_kind():
    refactor = manifest.load_template("refactor")
    merge = manifest.load_template("service-consolidation")
    assert TIERS.index(merge["risk_tier"]) >= TIERS.index(refactor["risk_tier"])
    assert set(refactor["required_gates"]) <= set(merge["required_gates"])
    assert set(refactor["path"]) <= set(merge["path"])
    assert set(refactor["no_silent_na"]) <= set(merge.get("no_silent_na", []))
    assert merge["entry_guards"]["IMPLEMENTATION"] == refactor["entry_guards"]["IMPLEMENTATION"]


def test_full_regression_cannot_be_silently_not_applicable():
    d = doc(task_type="service-consolidation", risk_tier="L3",
            gates=[{"gate": "full_regression", "status": "NOT_APPLICABLE"}])
    res = Result("x")
    manifest._required_gates(manifest.Ctx(d), res)
    assert any(f.rule_id == "MAN-015" and "full_regression" in f.message for f in res.findings)


def test_consolidation_is_behaviour_preserving_everywhere():
    assert "service-consolidation" in systest.BEHAVIOUR_PRESERVING
    assert "service-consolidation" in systest.CODE_TYPES
    from adlc import branch_env
    assert "service-consolidation" in branch_env.NEEDS_ENV


def test_requirement_clarity_wants_behaviour_acs(tmp_path):
    from adlc import requirement_clarity
    res = requirement_clarity.run(write(tmp_path, doc(task_type="service-consolidation", risk_tier="L3")))
    assert "REQ-007" in ids(res)


def test_clash_decisions_are_checked_when_leaving_design(tmp_path):
    d = doc(task_type="service-consolidation", risk_tier="L3", current_state="DESIGN", decisions=_decisions("bean_clash"))
    res = manifest.transition(write(tmp_path, d), "IMPLEMENTATION_PLAN")
    con = [f for f in res.findings if f.rule_id == "CON-001"]
    assert con and "bean_clash" in con[0].message
    d["decisions"] = _decisions()
    assert "CON-001" not in ids(manifest.transition(write(tmp_path, d), "IMPLEMENTATION_PLAN"))


def test_local_run_is_a_checklist_decision():
    assert "local_run" in capabilities.missing_decisions({"task_type": "service-consolidation", "decisions": []})


def test_analysis_evidence_is_required_and_must_pass(tmp_path):
    ev = tmp_path / "evidence"
    gaps = capabilities.consolidation_evidence(ev)
    assert {g[0] for g in gaps} == {"no evidence/compatibility*.json", "no evidence/config-merge*.json",
                                     "no evidence/beans*.json"}
    ev.mkdir()
    (ev / "compatibility.json").write_text(json.dumps({"ref": "abc", "retired": []}), encoding="utf-8")
    (ev / "config-merge.json").write_text(json.dumps({"validator": "config-merge", "status": "FAIL"}), encoding="utf-8")
    (ev / "beans.json").write_text(json.dumps({"validator": "beans", "status": "PASS"}), encoding="utf-8")
    gaps = capabilities.consolidation_evidence(ev)
    assert len(gaps) == 1 and "config-merge.json is FAIL" in gaps[0][0]


def test_cli_writes_config_merge_evidence(tmp_path, monkeypatch, capsys):
    from adlc.__main__ import main
    old, merged, out = tmp_path / "a.properties", tmp_path / "m.properties", tmp_path / "evidence" / "config-merge.json"
    old.write_text("limit=3\n", encoding="utf-8")
    merged.write_text("limit=9\n", encoding="utf-8")
    try:
        main(["config-merge", "--old", str(old), "--merged", str(merged), "--decision", "limit", "--out", str(out)])
    except SystemExit:
        pass
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "PASS"


OLD_SRC = "@Configuration class A { @Bean RestTemplate rt() { return null; } }\nclass U { private RestTemplate rt; }\n"


def _java(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _bean_trees(tmp_path, extra):
    old, merged = tmp_path / "old", tmp_path / "merged"
    _java(old / "A.java", OLD_SRC)
    _java(merged / "A.java", OLD_SRC)
    _java(merged / "P.java", extra)
    return str(old), str(merged)


def test_beans_decision_settles_a_changed_provider(tmp_path):
    old, merged = _bean_trees(tmp_path, "@Configuration class P { @Bean(defaultCandidate = false) "
                                        "RestTemplate pms() { return null; } }\n")
    blocked = capabilities.beans(old, merged)
    assert blocked.status == "FAIL" and "has no decision" in blocked.findings[0].message
    decided = capabilities.beans(old, merged, ["RestTemplate=pms bean is defaultCandidate=false"])
    assert decided.status == "PASS"
    assert decided.inputs["decisions"] == ["RestTemplate=pms bean is defaultCandidate=false"]
    assert any(f.message.endswith(": decided") for f in decided.findings)
    # the real problem still blocks: a decision for another type does not cover RestTemplate
    assert capabilities.beans(old, merged, ["ObjectMapper"]).status == "FAIL"


def test_cli_writes_beans_evidence_with_decisions(tmp_path):
    from adlc.__main__ import main
    old, merged = _bean_trees(tmp_path, "@Configuration class P { @Bean RestTemplate pms() { return null; } }\n")
    out = tmp_path / "evidence" / "beans.json"
    try:
        main(["beans", "--old", old, "--merged", merged, "--decision", "RestTemplate", "--out", str(out)])
    except SystemExit:
        pass
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "PASS"


def test_local_run_decision_values():
    def wanted(v):
        return capabilities.local_run_wanted({"decisions": [{"key": "local_run", "value": v}]})
    assert wanted("required: mocks for keycloak, kernel, websub")
    for v in ("not needed", "No", "n/a", "NOT_APPLICABLE", "skip - env only", ""):
        assert not wanted(v), v
    assert not capabilities.local_run_wanted({"decisions": []})


def test_local_run_needs_a_current_passing_record(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    head = commit_all(repo, "base")
    ev = tmp_path / "evidence"
    assert [g[0] for g in capabilities.local_run_gaps(ev, [])] == ["LRN-001"]
    ev.mkdir()
    rec = {"command": "run-local.sh smoke", "repo": str(repo), "exit_code": 1, "commit": head,
           "worktree_digest": systest.repo_digest(repo)}
    (ev / "local-run.json").write_text(json.dumps(rec), encoding="utf-8")
    gaps = capabilities.local_run_gaps(ev, [])
    assert gaps and "exited 1" in gaps[0][1]
    rec["exit_code"] = 0
    (ev / "local-run.json").write_text(json.dumps(rec), encoding="utf-8")
    assert capabilities.local_run_gaps(ev, []) == []
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    commit_all(repo, "later")
    gaps = capabilities.local_run_gaps(ev, [])
    assert gaps and "HEAD is" in gaps[0][1]


def test_local_run_mocks_block(tmp_path):
    repo = tmp_path / "repo"
    (repo / "mock").mkdir(parents=True)
    (repo / "mock" / "keycloak.json").write_text('{"request": {"url": "/auth"}}', encoding="utf-8")
    gaps = capabilities.local_run_gaps(tmp_path / "none", [str(repo)])
    assert "LRN-002" in {g[0] for g in gaps}


def test_commit_pr_checks_local_run_only_when_decided(tmp_path):
    d = doc(task_type="refactor", current_state="QUALITY_GATE",
            decisions=[{"key": "local_run", "value": "required", "by": "mohan"}])
    task = tmp_path / "t"
    task.mkdir()
    assert "LRN-001" in ids(manifest.transition(write(task, d), "COMMIT_PR"))
    d["decisions"][0]["value"] = "not needed"
    assert "LRN-001" not in ids(manifest.transition(write(task, d), "COMMIT_PR"))


def test_behaviour_acs_are_required_when_leaving_input_validation(tmp_path):
    """B152: the requirement_clarity guard is skipped off the ACCEPTANCE_REVIEW path, so REQ-007 never ran."""
    d = doc(task_type="service-consolidation", risk_tier="L3", current_state="INPUT_VALIDATION",
            tracker={"system": "github", "key": "#1384", "confirmed_by": "mohan"})
    assert "REQ-007" in ids(manifest.transition(write(tmp_path, d), "IMPACT_ANALYSIS"))
    d["requirements"]["acceptance_criteria"] = [
        {"id": "AC-1", "text": "WHEN any old endpoint is called THE SYSTEM SHALL return the same status, error body "
                               "and auth outcome as before, and the base tests stay green"}]
    assert "REQ-007" not in ids(manifest.transition(write(tmp_path, d), "IMPACT_ANALYSIS"))
    d["task_type"], d["risk_tier"] = "feature", "L2"
    d["requirements"]["acceptance_criteria"] = []
    assert "REQ-007" not in ids(manifest.transition(write(tmp_path, d), "IMPACT_ANALYSIS"))


def test_a_later_record_of_the_same_analysis_replaces_an_earlier_fail(tmp_path):
    """B182: 13 superseded milestone records blocked CON-002 on PMS-INTO-ADMIN although the latest of each passed."""
    import os
    ev = tmp_path / "evidence"
    ev.mkdir()
    (ev / "compatibility.json").write_text(json.dumps({"ref": "abc", "retired": []}), encoding="utf-8")
    (ev / "config-merge.json").write_text(json.dumps({"status": "PASS", "inputs": {"merged": "m.properties"}}),
                                          encoding="utf-8")
    old = ev / "beans-m3.json"
    old.write_text(json.dumps({"status": "FAIL", "inputs": {"old": "o", "merged": "m", "decisions": []}}), encoding="utf-8")
    new = ev / "beans-m7.json"
    new.write_text(json.dumps({"status": "PASS", "inputs": {"old": "o", "merged": "m", "decisions": ["RestTemplate"]}}),
                   encoding="utf-8")
    os.utime(old, (1_000, 1_000))
    assert capabilities.consolidation_evidence(ev) == []
    other = ev / "beans-pms.json"                   # another analysis (other trees) still counts on its own
    other.write_text(json.dumps({"status": "FAIL", "inputs": {"old": "pms", "merged": "m"}}), encoding="utf-8")
    gaps = capabilities.consolidation_evidence(ev)
    assert len(gaps) == 1 and "beans-pms.json is FAIL" in gaps[0][0]
    os.utime(new, (500, 500))                       # the FAIL is the newer one: it blocks again
    assert any("beans-m3.json is FAIL" in g[0] for g in capabilities.consolidation_evidence(ev))


def test_local_stack_inventory_and_test_baselines_are_checklist_decisions():
    """I109: the merge plan lists each source stack's components and the source test results it compares with."""
    missing = capabilities.missing_decisions({"task_type": "service-consolidation", "decisions": []})
    assert {"local_stack_inventory", "test_baselines"} <= set(missing)
