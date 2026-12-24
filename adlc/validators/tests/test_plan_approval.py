"""I127: fewer approvals for what the person already approved.

HOTLIST-INTO-ADMIN asked the person for about 53 approval records: 17 scope_change (most for helm, deploy, CI and .adlc
paths the approved plan listed), 45 test_change (almost all for tests the plan moved or added), a budget exception
and a subtasks waiver it had already given the task before. These tests pin what one plan approval now covers, and
that an edit to an accepted test, an unnamed sensitive file and a path added after the approval still need a person.
"""
import json
import subprocess
from pathlib import Path

from test_sdlc import commit_all, doc, git, ids, svc, write  # noqa: F401

from adlc import change_scope, guard, records, task, test_integrity, usage

PLAN = "packets/IMPLEMENTATION_PLAN.md"


def _manifest(tmp_path, repo, paths):
    scope = {"module": "svc", "repositories": [{"name": "svc", "path": str(repo)}], "approved_paths": paths}
    return write(tmp_path, doc(scope=scope, current_state="IMPLEMENTATION"))       # B229: writes start here


def _approve_plan(m):
    res = records.approval_add(m, "plan", "Mohanachandran S", "plan reviewed", PLAN)
    assert res.status == "PASS", res.to_text()


def test_plan_approval_copies_the_paths_it_was_given(tmp_path, monkeypatch):
    empty = write(tmp_path, doc(scope={"module": "svc", "repositories": [], "approved_paths": []}), "empty.json")
    assert "REC-001" in ids(records.approval_add(empty, "plan", "Mohanachandran S", "ok", PLAN))
    m = write(tmp_path, doc())
    assert "MAN-010" in ids(records.approval_add(m, "plan", "software-developer", "ok", PLAN))
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    assert "APR-003" in ids(records.approval_add(m, "plan", "Mohanachandran S", "ok", PLAN))
    monkeypatch.delenv("ADLC_SUBAGENT")
    _approve_plan(m)
    rec = json.loads(Path(m).read_text(encoding="utf-8"))["approvals"][-1]
    assert rec["action"] == "plan" and rec["covers"] == ["src/main/java/x/**", "src/test/java/x/**"]


def test_plan_grants_named_sensitive_areas_only():
    d = {"approvals": [{"action": "plan", "approver": "M", "reason": "r", "scope": PLAN, "timestamp": "t",
                        "covers": ["helm/admin-hotlist/**", ".github/workflows/push-trigger.yml", ".adlc/**",
                                   "admin/**", "**/*.properties"]}],
         "scope": {"approved_paths": ["helm/admin-hotlist/**", "deploy/admin/**"]}}
    granted = {g for _, g in change_scope.scope_grants(d)}
    assert granted == {"helm/admin-hotlist/**", ".github/workflows/push-trigger.yml", ".adlc/**"}
    # a wide entry reaching a Dockerfile, a glob over config files and a path added after the approval are not granted
    assert not any(change_scope._match("admin/Dockerfile", g) for g in granted)
    assert not any(change_scope._match("deploy/admin/install.sh", g) for g in granted)


def test_change_scope_and_guard_honour_the_plan(svc, tmp_path):  # noqa: F811
    (svc / "helm/admin-hotlist").mkdir(parents=True)
    (svc / "helm/admin-hotlist/values.yaml").write_text("a: 1\n", encoding="utf-8")
    (svc / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
    base = commit_all(svc, "base")
    m = _manifest(tmp_path, svc, ["src/**", "helm/admin-hotlist/**", "**"])
    (svc / "helm/admin-hotlist/values.yaml").write_text("a: 2\n", encoding="utf-8")
    (svc / "Dockerfile").write_text("FROM y\n", encoding="utf-8")
    before = change_scope.run(str(svc), base, m)
    assert {f.path for f in before.findings if f.rule_id == "SCP-002" and not f.approved_by} == \
        {"helm/admin-hotlist/values.yaml", "Dockerfile"}
    _approve_plan(m)
    after = change_scope.run(str(svc), base, m)
    open_ = {f.path for f in after.findings if f.rule_id == "SCP-002" and not f.approved_by}
    assert open_ == {"Dockerfile"}                       # `**` is not the person naming the Dockerfile
    assert guard.check_write(str(svc / "helm/admin-hotlist/values.yaml"), m, str(svc)).status == "PASS"
    assert "GRD-004" in ids(guard.check_write(str(svc / "Dockerfile"), m, str(svc)))


def _frozen(svc, tmp_path):  # noqa: F811
    m = _manifest(tmp_path, svc, ["src/main/java/x/**", "src/test/java/x/**"])
    first = test_integrity.run(str(svc), "HEAD", manifest_path=m)
    assert first.status == "PASS" and "TIN-010" in ids(first), first.to_text()
    return m


def test_new_and_moved_tests_under_the_plan_need_no_test_change(svc, tmp_path):  # noqa: F811
    m = _frozen(svc, tmp_path)
    (svc / "src/test/java/x/moved").mkdir()
    git(svc, "mv", "src/test/java/x/SvcTest.java", "src/test/java/x/moved/SvcTest.java")
    (svc / "src/test/java/x/NewTest.java").write_text(
        "class NewTest {\n  @Test\n  void three() { assertEquals(1, new Svc().f()); }\n}\n", encoding="utf-8")
    blocked = test_integrity.run(str(svc), "HEAD", manifest_path=m)
    assert "TIN-009" in ids(blocked)                      # no plan approval yet: the freeze holds as before
    _approve_plan(m)
    res = test_integrity.run(str(svc), "HEAD", manifest_path=m)
    assert "TIN-009" not in ids(res), res.to_text()
    accepted = {f.path for f in res.findings if f.rule_id == "TIN-011"}
    assert accepted == {"src/test/java/x/NewTest.java", "src/test/java/x/moved/SvcTest.java", "src/test/java/x/SvcTest.java"}
    files = json.loads(Path(m).read_text(encoding="utf-8"))["scope"]["test_freeze"]["files"]
    assert "src/test/java/x/SvcTest.java" not in files and "src/test/java/x/moved/SvcTest.java" in files
    assert not [a for a in json.loads(Path(m).read_text(encoding="utf-8"))["approvals"] if a.get("consumed_by")]


def test_weakening_an_accepted_test_still_needs_a_person(svc, tmp_path):  # noqa: F811
    m = _frozen(svc, tmp_path)
    _approve_plan(m)
    # a move that drops a test method: the new file is accepted, the removal of the accepted one is not
    (svc / "src/test/java/x/moved").mkdir()
    git(svc, "mv", "src/test/java/x/SvcTest.java", "src/test/java/x/moved/SvcTest.java")
    (svc / "src/test/java/x/moved/SvcTest.java").write_text(
        "class SvcTest {\n  @Test\n  void returnsOne() { assertEquals(1, new Svc().f()); }\n}\n", encoding="utf-8")
    res = test_integrity.run(str(svc), "HEAD", manifest_path=m)
    assert [f.path for f in res.findings if f.rule_id == "TIN-009"] == ["src/test/java/x/SvcTest.java"]
    # a new test outside the plan's paths is not covered
    (svc / "src/test/java/y").mkdir(parents=True)
    (svc / "src/test/java/y/OtherTest.java").write_text("class OtherTest {}\n", encoding="utf-8")
    res = test_integrity.run(str(svc), "HEAD", manifest_path=m)
    assert "src/test/java/y/OtherTest.java" in {f.path for f in res.findings if f.rule_id == "TIN-009"}


def test_comment_only_edit_is_accepted_and_a_real_edit_is_not(svc, tmp_path):  # noqa: F811
    m = _frozen(svc, tmp_path)
    path = svc / "src/test/java/x/SvcTest.java"
    text = path.read_text(encoding="utf-8")
    path.write_text("// the merged app answers 403 here\n" + text, encoding="utf-8")
    res = test_integrity.run(str(svc), "HEAD", manifest_path=m)
    assert "TIN-009" not in ids(res) and "TIN-011" in ids(res), res.to_text()
    commit_all(svc, "comment")
    path.write_text(text.replace("assertNotEquals(2", "assertNotEquals(3"), encoding="utf-8")
    assert "TIN-009" in ids(test_integrity.run(str(svc), "HEAD", manifest_path=m))
    # `//` inside a string is not a comment: a changed expected URL is a real edit
    url = 'class T {\n  @Test void u() { assertEquals("http://a/x", f()); } // why\n}\n'
    assert test_integrity._comment_only(url, "// moved\n" + url, "T.java")
    assert not test_integrity._comment_only(url, url.replace("http://a", "http://b"), "T.java")
    assert not test_integrity._comment_only("x = 1\n", "x = 1  # why\n", "t.py")


def test_service_consolidation_budget_is_not_lowered_by_risk():
    b = usage.load_budget({"task_type": "service-consolidation", "risk_tier": "L3"})
    assert (b["per_task"], b["per_state"], b["per_subagent"], b["packet_max_chars"]) == (24000000, 2500000, 2500000, 30000)
    assert b["hot_states"]["IMPLEMENTATION"] == 16000000
    feature = usage.load_budget({"task_type": "feature", "risk_tier": "L3"})
    assert (feature["per_task"], feature["per_state"], feature["per_subagent"]) == (12000000, 800000, 500000)


def test_inherit_carries_the_subtasks_waiver_for_the_same_ticket_only(monkeypatch, tmp_path):
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path / "tasks"))
    p = Path(task.run("new", "HOT", "service-consolidation").inputs["manifest"])
    d = json.loads(p.read_text(encoding="utf-8"))
    d["tracker"] = {"system": "github", "key": "mosip/admin-services#1384",
                    "url": "https://github.com/mosip/admin-services/issues/1384",
                    "subtasks_waived": {"action": "subtasks_waiver", "approver": "Mohanachandran S", "reason": "one issue",
                                        "scope": "#1384 subtasks", "timestamp": "2026-12-14T12:49:00Z"}}
    p.write_text(json.dumps(d), encoding="utf-8")
    same = Path(task.run("new", "SYNC", "service-consolidation", inherit="HOT").inputs["manifest"])
    res = records.tracker_link(str(same), "mosip/admin-services#1384",
                               "https://github.com/mosip/admin-services/issues/1384", "Mohanachandran S")
    assert res.status == "PASS", res.to_text()
    t = json.loads(same.read_text(encoding="utf-8"))["tracker"]
    assert t["subtasks_waived"]["approver"] == "Mohanachandran S" and t["subtasks_waived"]["inherited_from"] == "HOT"
    other = Path(task.run("new", "OTHER", "service-consolidation", inherit="HOT").inputs["manifest"])
    records.tracker_link(str(other), "mosip/admin-services#1500",
                         "https://github.com/mosip/admin-services/issues/1500", "Mohanachandran S")
    assert "subtasks_waived" not in json.loads(other.read_text(encoding="utf-8"))["tracker"]
    plain = Path(task.run("new", "PLAIN", "service-consolidation").inputs["manifest"])
    records.tracker_link(str(plain), "mosip/admin-services#1384",
                         "https://github.com/mosip/admin-services/issues/1384", "Mohanachandran S")
    assert "subtasks_waived" not in json.loads(plain.read_text(encoding="utf-8"))["tracker"]
