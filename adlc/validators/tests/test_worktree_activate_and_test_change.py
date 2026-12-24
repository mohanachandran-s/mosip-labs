"""B227: a task worktree does not switch the main checkout's active task. B228: test_change clears TIN-001/3/4."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from adlc import test_integrity, workspace


def _git(*a):
    subprocess.run(["git", *a], check=True, capture_output=True)


def test_set_active_is_refused_inside_a_task_worktree(tmp_path, monkeypatch):
    main = tmp_path / "main"
    (main / ".adlc-work/tasks/T1").mkdir(parents=True)
    _git("init", "-q", str(main))
    (main / "a.txt").write_text("x", encoding="utf-8")
    _git("-C", str(main), "add", "a.txt")
    _git("-C", str(main), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    wt = main / ".adlc-work/worktrees/T1"
    _git("-C", str(main), "worktree", "add", "-q", str(wt))
    assert workspace.worktree_task(wt) == "T1"
    assert workspace.worktree_task(main) == ""
    monkeypatch.chdir(wt)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    assert workspace.set_active("T1", wt) is False


def test_a_test_change_clears_removed_tests_but_not_tin_005(tmp_path):
    r = tmp_path / "r"
    (r / "src/test/java").mkdir(parents=True)
    _git("init", "-q", str(r))
    t = r / "src/test/java/ATest.java"
    t.write_text("class ATest {\n @Test void a() { assertEquals(1, 1); }\n @Test void b() { assertEquals(2, 2); }\n}\n",
                 encoding="utf-8")
    _git("-C", str(r), "add", ".")
    _git("-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    t.write_text("class ATest {\n @Test void a() { assertEquals(1, 1); }\n}\n", encoding="utf-8")
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps({"task_type": "review-round", "approvals": []}), encoding="utf-8")
    assert test_integrity.run(str(r), "HEAD", None, False, str(m)).status == "FAIL"     # the real problem blocks
    m.write_text(json.dumps({"task_type": "review-round", "approvals": [
        {"action": "test_change", "scope": "src/test/java/ATest.java", "approver": "Mohanachandran S", "reason": "C8"}]}),
        encoding="utf-8")
    res = test_integrity.run(str(r), "HEAD", None, False, str(m))
    assert not [f for f in res.findings if f.rule_id in ("TIN-001", "TIN-003") and not f.approved_by]
