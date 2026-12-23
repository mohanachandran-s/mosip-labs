"""I154: one round of review comments is one small task, not one full pipeline per comment (ARCH-REVIEW-FIXES ran
the whole refactor path for three architect comments and was still planning after an hour)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_sdlc import doc, write

from adlc import guard, manifest, packets, review_round
from adlc.result import Result


def _m(tmp_path, state="IMPLEMENTATION_PLAN"):
    d = doc()
    d.update(task_type="review-round", current_state=state)
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    return write(tmp_path, d)


def _doc(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))


def _ids(res):
    return {f.rule_id for f in res.findings if f.severity == "BLOCK"}


def _add(m, cid, summary, cls, source="", files=None):
    """A point the person agreed to in the discussion (I163)."""
    res = review_round.add(m, cid, summary, cls, source, files)
    if res.status == "PASS":
        assert review_round.decide(m, cid, "agreed", "agreed in the discussion", f"fix {cid}").status == "PASS"
    return res


def _enforce(m, to_state):
    res = Result("t")
    d = _doc(m)
    packets.enforce(m, to_state, d, res)
    return res


def test_the_template_skips_design_and_the_second_review():
    tpl = manifest.load_template("review-round")
    for skipped in ("IMPACT_ANALYSIS", "DESIGN", "TESTCASE_DESIGN", "FRESH_CONTEXT_REVIEW", "SYSTEM_TEST_EXECUTION"):
        assert skipped not in tpl["path"]
    assert {"build", "unit_tests", "secrets", "change_scope"} <= set(tpl["required_gates"])
    assert "review-round" in manifest.load_workflow()["task_types"]


def test_the_round_cannot_start_until_a_person_closes_it(tmp_path):
    m = _m(tmp_path)
    assert "RVR-001" in _ids(_enforce(m, "REPO_READY"))                        # no comments
    assert _add(m, "C1", "move search classes back", "code", "architect").status == "PASS"
    assert _add(m, "C2", "drop the module switches", "code").status == "PASS"
    assert "RVR-001" in _ids(_enforce(m, "REPO_READY"))                        # nobody closed it
    assert review_round.close(m, "orchestrator", "done").status == "FAIL"     # an agent never closes it
    assert review_round.close(m, "Mohanachandran S", "").status == "FAIL"
    assert review_round.close(m, "Mohanachandran S", "architect review of 12-22").status == "PASS"
    assert not {"RVR-001", "RVR-002", "RVR-003"} & _ids(_enforce(m, "REPO_READY"))
    assert not manifest.manifest_tampered(m)


def test_a_comment_after_the_close_goes_to_the_next_round(tmp_path):
    m = _m(tmp_path)
    _add(m, "C1", "x", "local")
    review_round.close(m, "Mohanachandran S", "complete")
    res = _add(m, "C2", "late comment", "code")
    assert "RVR-005" in _ids(res) and len(_doc(m)["review_round"]["comments"]) == 1


def test_a_design_comment_blocks_the_round(tmp_path):
    m = _m(tmp_path)
    _add(m, "C1", "split admin into two services", "design")
    review_round.close(m, "Mohanachandran S", "complete")
    assert "RVR-003" in _ids(_enforce(m, "REPO_READY"))


def test_every_comment_is_fixed_or_answered_before_the_commit(tmp_path):
    m = _m(tmp_path)
    _add(m, "C1", "a", "local")
    _add(m, "C2", "b", "code")
    review_round.close(m, "Mohanachandran S", "complete")
    d = _doc(m); d["current_state"] = "QUALITY_GATE"; Path(m).write_text(json.dumps(d), encoding="utf-8")
    manifest.stamp_manifest(m)
    assert "RVR-004" in _ids(_enforce(m, "COMMIT_PR"))
    assert review_round.resolve(m, "C1", "fixed", "").status == "FAIL"        # a note is required
    assert review_round.resolve(m, "C1", "fixed", "abc1234").status == "PASS"
    assert review_round.resolve(m, "C2", "replied", "kept: the switch is the documented opt-out").status == "PASS"
    assert "RVR-004" not in _ids(_enforce(m, "COMMIT_PR"))


def test_a_behaviour_comment_needs_the_api_rigs_and_only_then(tmp_path):
    m = _m(tmp_path, "QUALITY_GATE")
    _add(m, "C1", "a", "code")
    review_round.close(m, "Mohanachandran S", "complete")
    review_round.resolve(m, "C1", "fixed", "abc")
    assert "SYS-001" not in _ids(_enforce(m, "COMMIT_PR"))
    assert "RVR-004" not in _ids(_enforce(m, "COMMIT_PR"))
    m2 = _m(tmp_path / "b", "QUALITY_GATE")
    _add(m2, "C1", "return 404 not 500", "behaviour")
    review_round.close(m2, "Mohanachandran S", "complete")
    review_round.resolve(m2, "C1", "fixed", "abc")
    assert "SYS-001" in _ids(_enforce(m2, "COMMIT_PR"))


def test_closing_the_round_is_the_persons_decision_in_the_guard():
    assert guard._ANY_VERB.search("adlc round close --approver x --reason y")
    assert any(rx.search("round close --approver x") for rx, _ in guard._DECISION_VERBS)
    assert not any(rx.search("round add --comment C1") for rx, _ in guard._DECISION_VERBS)


def test_plan_shows_the_steps_and_their_typical_minutes(tmp_path):
    tasks = tmp_path / "tasks"
    old = tasks / "OLD"
    old.mkdir(parents=True)
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    at = lambda m: (t0 + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (old / "task-manifest.json").write_text(json.dumps({"state_history": [
        {"from": "REPO_READY", "to": "IMPLEMENTATION", "at": at(0)},
        {"from": "IMPLEMENTATION", "to": "DETERMINISTIC_VALIDATION", "at": at(40)},
        {"from": "DETERMINISTIC_VALIDATION", "to": "UNIT_INTEGRATION_TEST", "at": at(45)}]}), encoding="utf-8")
    m = _m(tasks / "NEW")
    _add(m, "C1", "a", "code")
    (f,) = [f for f in review_round.plan(m).findings if f.rule_id == "RVR-007"]
    assert "IMPLEMENTATION ~40 min" in f.message and "DETERMINISTIC_VALIDATION ~5 min" in f.message
    assert "DESIGN" in f.message.split("not run")[1] and "API test rigs only if" in f.message


def test_points_are_discussed_and_only_agreed_ones_are_fixed(tmp_path):
    """I163: the person discusses each point; the round closes only when every point is agreed or dropped, and only
    the agreed ones are fixed."""
    m = _m(tmp_path)
    assert review_round.add(m, "C1", "merge ModuleConfiguration into the import config", "code").status == "PASS"
    assert review_round.add(m, "C2", "one shared environment post-processor", "code").status == "PASS"
    assert review_round.close(m, "Mohanachandran S", "discussion done").status == "FAIL"     # both still open
    assert "RVR-008" in _ids(_enforce(m, "REPO_READY"))
    assert review_round.decide(m, "C1", "agreed", "", "x").status == "FAIL"                  # agree needs a why
    assert review_round.decide(m, "C1", "agreed", "one less class per module",
                               "fold HotlistModuleConfiguration into HotlistModuleImportConfig").status == "PASS"
    assert review_round.close(m, "Mohanachandran S", "discussion done").status == "FAIL"     # C2 still open
    assert review_round.decide(m, "C2", "dropped", "each module keeps its own keys").status == "PASS"
    closed = review_round.close(m, "Mohanachandran S", "discussion done")
    assert closed.status == "PASS"
    shown = [f.message for f in closed.findings if f.rule_id == "RVR-010"]
    assert any("fix C1" in x and "HotlistModuleImportConfig" in x and "one less class" in x for x in shown)
    assert any("dropped C2" in x for x in shown)
    assert not _ids(_enforce(m, "REPO_READY")) & {"RVR-001", "RVR-008", "RVR-009"}
    assert review_round.decide(m, "C2", "agreed", "changed my mind", "share it").status == "FAIL"   # list is bound
    d = _doc(m)
    d["review_round"]["comments"][0]["fix"] = "something else"                # an edit after the close
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    assert "RVR-009" in _ids(_enforce(m, "REPO_READY"))


def test_a_dropped_point_is_not_needed_before_the_commit(tmp_path):
    m = _m(tmp_path, "QUALITY_GATE")
    _add(m, "C1", "rename x", "local")
    review_round.add(m, "C2", "share the mapper", "code")
    review_round.decide(m, "C2", "dropped", "not now")
    assert review_round.resolve(m, "C2", "fixed", "abc").status == "FAIL"     # not on the fix list
    assert review_round.resolve(m, "C1", "fixed", "abc1234").status == "PASS"
    assert "RVR-004" not in _ids(_enforce(m, "COMMIT_PR"))


def test_impacted_areas_are_noted_on_the_point_and_shown(tmp_path):
    """I163: the discussion notes what else a point touches, so the fix list names every place to change."""
    m = _m(tmp_path)
    review_round.add(m, "C1", "fold ModuleConfiguration into the import config", "code",
                     impacts=["the same pattern in PMS and syncdata"])
    assert review_round.add(m, "C1", "", "", impacts=["FullApplicationContextTest"],
                            files=["admin/admin-service/AGENTS.md"]).status == "PASS"       # found later
    res = review_round.decide(m, "C1", "agreed", "one class less per module", "fold it",
                              impacts=["upgrade guide"])
    line = next(f.message for f in res.findings if f.rule_id == "RVR-010")
    for part in ("PMS and syncdata", "FullApplicationContextTest", "upgrade guide", "AGENTS.md"):
        assert part in line
    assert review_round.close(m, "Mohanachandran S", "discussion done").status == "PASS"
    assert review_round.add(m, "C1", "", "", impacts=["late"]).status == "FAIL"           # bound at the close


def test_the_list_shows_the_point_as_agreed(tmp_path):
    """I167: a point that changed in the discussion reads as agreed, not as first raised."""
    m = _m(tmp_path)
    review_round.add(m, "C18", "OPEN: interceptor key, discuss at the end", "behaviour")
    res = review_round.decide(m, "C18", "agreed", "the key Hibernate reads", "pass it as AvailableSettings.INTERCEPTOR",
                              summary="syncdata and PMS: interceptor under the correct key")
    line = next(f.message for f in res.findings if f.rule_id == "RVR-010")
    assert "OPEN" not in line and "correct key" in line and "AvailableSettings" in line
    review_round.close(m, "Mohanachandran S", "done")
    d = _doc(m)
    d["review_round"]["comments"][0]["summary_agreed"] = "something else"      # bound by the close
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    assert "RVR-009" in _ids(_enforce(m, "REPO_READY"))


def test_a_long_discussion_is_told_to_compact(tmp_path, monkeypatch):
    """I168: near context_warn the round says the points are saved and the person can /compact now."""
    from adlc import usage
    m = _m(tmp_path)
    review_round.add(m, "C1", "x", "local")
    monkeypatch.setattr(usage, "current_context", lambda *a: (190_000, "t.jsonl"))
    res = review_round.decide(m, "C1", "agreed", "why", "fix")
    assert any(f.rule_id == "RVR-011" and f.severity == "WARN" for f in res.findings)
    monkeypatch.setattr(usage, "current_context", lambda *a: (20_000, "t.jsonl"))
    review_round.add(m, "C2", "y", "local")
    quiet = review_round.decide(m, "C2", "agreed", "why", "fix")
    assert not any(f.rule_id == "RVR-011" for f in quiet.findings)
    closed = review_round.close(m, "Mohanachandran S", "done")
    assert any(f.rule_id == "RVR-011" and f.severity == "INFO" for f in closed.findings)
