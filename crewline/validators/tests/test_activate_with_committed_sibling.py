"""MOSIP-45836 (partner-management-services) on a Crewline 0.12.0 pre-release: the task could not be activated to commit its own work.

B94: TSK-013 refused `task activate` whenever another open task listed the same checkout and the checkout had any
uncommitted change. MOSIP-45834 and MOSIP-45841 were committed and only waiting for a push, so they stayed open, and
the uncommitted changes were MOSIP-45836's own. Now a dirty path blocks only when the other task's plan covers it
(approved_paths or a scope_change grant) and this task's does not. A task with no approved_paths covers every path.
"""
import json

from test_sdlc import commit_all, git, ids  # noqa: F401

from crewline import task
from crewline.result import BLOCK


def _tasks(tmp_path, monkeypatch, t1_paths, t3_paths):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("r\n", encoding="utf-8")
    (repo / "partner").mkdir()
    (repo / "partner" / "Svc.java").write_text("class Svc {}\n", encoding="utf-8")
    commit_all(repo, "base")
    monkeypatch.setenv("CREWLINE_TASKS", str(tmp_path / "tasks"))
    for tid, kind in (("T-one", "refactor"), ("T-three", "feature")):
        assert task.run("new", tid, kind, None, None, None, None, [str(repo)]).status == "PASS"
    for tid, paths in (("T-one", t1_paths), ("T-three", t3_paths)):
        m = tmp_path / "tasks" / tid / "task-manifest.json"
        d = json.loads(m.read_text(encoding="utf-8"))
        d.setdefault("scope", {})["approved_paths"] = paths
        m.write_text(json.dumps(d), encoding="utf-8")
    return repo


def test_own_uncommitted_work_does_not_block_activation(tmp_path, monkeypatch):
    repo = _tasks(tmp_path, monkeypatch, ["partner/**", "README.md"], ["local-dev-setup/**", "README.md"])
    (repo / "local-dev-setup").mkdir()
    (repo / "local-dev-setup" / "run.sh").write_text("echo\n", encoding="utf-8")
    (repo / "README.md").write_text("T3 section\n", encoding="utf-8")       # both tasks cover it; T3's own edit
    res = task.run("activate", "T-three")
    assert "TSK-013" not in ids(res) and res.status == "PASS"


def test_other_tasks_uncommitted_work_still_blocks(tmp_path, monkeypatch):
    repo = _tasks(tmp_path, monkeypatch, ["partner/**"], ["local-dev-setup/**"])
    (repo / "partner" / "Svc.java").write_text("class Svc { int x; }\n", encoding="utf-8")
    res = task.run("activate", "T-three")
    (f,) = [f for f in res.findings if f.rule_id == "TSK-013"]
    assert f.severity == BLOCK and "partner/Svc.java" in f.message and "T-one" in f.message


def test_scope_change_grant_counts_as_this_tasks_path(tmp_path, monkeypatch):
    repo = _tasks(tmp_path, monkeypatch, [], ["local-dev-setup/**"])       # T-one: no approved_paths, covers all
    m = tmp_path / "tasks" / "T-three" / "task-manifest.json"
    d = json.loads(m.read_text(encoding="utf-8"))
    d.setdefault("approvals", []).append({"action": "scope_change", "approver": "mohan", "reason": "r",
                                          "scope": "api-test/pom.xml", "timestamp": "2026-12-03T00:00:00Z"})
    m.write_text(json.dumps(d), encoding="utf-8")
    (repo / "api-test").mkdir()
    (repo / "api-test" / "pom.xml").write_text("<p/>\n", encoding="utf-8")
    assert "TSK-013" not in ids(task.run("activate", "T-three"))
    (repo / "partner" / "Svc.java").write_text("class Svc { int y; }\n", encoding="utf-8")   # not T3's
    assert "TSK-013" in ids(task.run("activate", "T-three"))
