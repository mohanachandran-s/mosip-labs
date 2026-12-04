"""I61: the task list shows the approved token ceiling when a person's token_budget exception is in force."""
import json

from crewline import task


def _doc(tmp_path, monkeypatch, exceptions):
    tid = "MOSIP-1"
    (tmp_path / tid).mkdir()
    (tmp_path / tid / "usage.json").write_text(json.dumps({
        "budget": {"per_task": 4_000_000, "metric": "weighted"},
        "overall": {"weighted": 14_764_518, "budgeted": 14_764_518}}), encoding="utf-8")
    monkeypatch.setattr(task, "tasks_root", lambda: tmp_path)
    return {"task_id": tid, "exceptions": exceptions}


def test_approved_ceiling_is_shown(tmp_path, monkeypatch):
    doc = _doc(tmp_path, monkeypatch, [{"gate": "token_budget", "approver": "p", "reason": "r",
                                        "timestamp": "2026-12-04T10:17:01Z", "budget_limit": 26_000_000}])
    note = task._budget_note(doc)
    assert "14,764,518/26,000,000 approved (default 4,000,000)" in note and "x)" not in note


def test_inherited_exception_does_not_count(tmp_path, monkeypatch):
    doc = _doc(tmp_path, monkeypatch, [{"gate": "token_budget", "approver": "p", "reason": "r",
                                        "timestamp": "2026-11-30T09:55:49Z", "inherited_from": "MOSIP-2"}])
    assert task._budget_note(doc) == "tokens weighted 14,764,518/4,000,000 (3.7x)"


def test_gat004_names_the_command(tmp_path):
    """I62: GAT-004 says which repository lacks what, and the command that records a base."""
    import json as _j
    from crewline import gates
    m = tmp_path / "task-manifest.json"
    m.write_text(_j.dumps({"task_id": "MOSIP-9", "current_state": "DETERMINISTIC_VALIDATION",
                           "scope": {"repositories": [{"name": "svc", "path": str(tmp_path), "role": "primary"}]}}),
                 encoding="utf-8")
    res = gates.refresh(str(m), state="DETERMINISTIC_VALIDATION")
    f = next(f for f in res.findings if f.rule_id == "GAT-004")
    assert "svc: no base commit" in f.message and "crewline paths base --id MOSIP-9" in (f.remediation or "")
