"""B143: a gates refresh of a finished task reads a shared checkout that holds other work; it keeps the task's PASS."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from crewline import gates
from crewline.result import BLOCK, Result


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, name: str, msg: str) -> str:
    (repo / name).write_text(msg + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _setup(tmp_path: Path, monkeypatch, state: str):
    repo = tmp_path / "svc"
    repo.mkdir()
    _git(repo, "init", "-q")
    base = _commit(repo, "a.txt", "root")
    task_head = _commit(repo, "b.txt", "MOSIP-9 the task")
    m = tmp_path / "task" / "task-manifest.json"
    m.parent.mkdir()
    m.write_text(json.dumps({
        "task_id": "MOSIP-9", "task_type": "bugfix", "current_state": state, "tracker": {"key": "MOSIP-9"},
        "scope": {"repositories": [{"name": "svc", "path": str(repo), "baseline_commit": base, "role": "primary"}]},
        "gates": [{"gate": "coding_standards", "status": "PASS", "checked_at_commit": task_head}]}), encoding="utf-8")
    bad = Result("coding-standards")
    bad.add("CS-001", BLOCK, "587 files out of scope")
    monkeypatch.setitem(gates.REPO_RUNNERS, "coding_standards", lambda r: bad.finish())
    monkeypatch.setattr(gates, "_select", lambda ctx, s, every: ["coding_standards"])
    monkeypatch.setattr(gates.manifest, "changed_repos", lambda doc: doc["scope"]["repositories"])
    return repo, m


def _status(m: Path) -> str:
    return next(g for g in json.loads(m.read_text(encoding="utf-8"))["gates"] if g["gate"] == "coding_standards")["status"]


def test_committed_task_keeps_pass_when_the_checkout_holds_other_uncommitted_work(tmp_path, monkeypatch):
    repo, m = _setup(tmp_path, monkeypatch, "PR_CLOSEOUT")
    (repo / "a.txt").write_text("other task's edit\n", encoding="utf-8")
    res = gates.refresh(str(m), every=True)
    assert any(f.rule_id == "GAT-006" and "uncommitted" in f.message for f in res.findings)
    assert _status(m) == "PASS"


def test_pass_is_kept_when_other_work_was_committed_after_it(tmp_path, monkeypatch):
    repo, m = _setup(tmp_path, monkeypatch, "COMMIT_PR")
    _commit(repo, "c.txt", "MOSIP-45835 another task")
    res = gates.refresh(str(m), every=True)
    assert any(f.rule_id == "GAT-006" and "MOSIP-45835" in f.message for f in res.findings)
    assert _status(m) == "PASS"


def test_a_real_regression_on_the_task_own_tree_is_still_recorded(tmp_path, monkeypatch):
    repo, m = _setup(tmp_path, monkeypatch, "COMMIT_PR")
    _commit(repo, "d.txt", "MOSIP-9 follow-up")
    (repo / "a.txt").write_text("the task's own uncommitted edit\n", encoding="utf-8")
    res = gates.refresh(str(m), every=True)
    assert not any(f.rule_id == "GAT-006" for f in res.findings)
    assert _status(m) == "FAIL"
