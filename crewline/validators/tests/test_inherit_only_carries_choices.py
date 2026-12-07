"""B105: `task new --inherit` carries only the person's base-branch and worktree choice.

T2 (MOSIP-45835) was created with --inherit MOSIP-45836 and got all 15 of T3's exceptions (build, unit_tests,
system_tests, full_regression, dependency_security, token_budget, ...), T3's create_tracker_item approval and T3's
tracker record. T3's gates would then have shown as EXCEPTED in T2, whose job was to run them.
"""
import json
from pathlib import Path

from test_sdlc import doc, ids, write  # noqa: F401

from crewline import gates, manifest, task, usage

EXC = {"action": "gate_exception", "approver": "M", "reason": "r", "scope": "s", "timestamp": "2026-12-01T00:00:00Z",
       "follow_up": "T2"}


def _src(monkeypatch, tmp_path):
    monkeypatch.setenv("CREWLINE_TASKS", str(tmp_path / "tasks"))
    first = task.run("new", "T3", "feature")
    p = Path(first.inputs["manifest"])
    d = json.loads(p.read_text(encoding="utf-8"))
    d["approvals"] = [{**EXC, "action": "base_branch", "scope": "microservice-merge"},
                      {**EXC, "action": "create_tracker_item"}]
    d["exceptions"] = [{**EXC, "action": "worktree_exception", "gate": "worktree"},
                       {**EXC, "gate": "system_tests"}, {**EXC, "gate": "token_budget"}]
    d["tracker"] = {"key": "MOSIP-45836", "url": "https://jira.example/browse/MOSIP-45836", "confirmed_by": "M"}
    p.write_text(json.dumps(d), encoding="utf-8")


def test_new_task_copies_only_base_branch_and_worktree(monkeypatch, tmp_path):
    _src(monkeypatch, tmp_path)
    res = task.run("new", "T2", "dependency-upgrade", inherit="T3")
    d = json.loads(Path(res.inputs["manifest"]).read_text(encoding="utf-8"))
    assert [a["action"] for a in d["approvals"]] == ["base_branch"]
    assert [e["gate"] for e in d["exceptions"]] == ["worktree"]
    assert d.get("tracker", {}).get("key") != "MOSIP-45836"


def test_records_already_copied_are_ignored_and_named(tmp_path):
    copied = [{**EXC, "gate": g, "inherited_from": "T3"} for g in ("system_tests", "build", "token_budget")]
    copied.append({**EXC, "action": "worktree_exception", "gate": "worktree", "inherited_from": "T3"})
    d = doc(exceptions=copied,
            approvals=[{**EXC, "action": "create_tracker_item", "inherited_from": "T3"},
                       {**EXC, "action": "base_branch", "inherited_from": "T3"}])
    m = write(tmp_path, d)
    assert not gates._open_exception(d, "system_tests") and not gates._open_exception(d, "build")
    assert gates._open_exception(d, "worktree")
    assert usage.budget_exception(d) is None
    assert manifest._approval_live(d, d["approvals"][1], "base_branch")
    assert not manifest._approval_live(d, d["approvals"][0], "create_tracker_item")
    res = manifest.check(m)
    inh = [f for f in res.findings if f.rule_id == "INH-001"]
    assert inh and "system_tests (from T3)" in inh[0].message and "worktree" not in inh[0].message


def test_this_tasks_own_exception_still_counts(tmp_path):
    d = doc(exceptions=[{**EXC, "gate": "system_tests"}])
    assert gates._open_exception(d, "system_tests")
