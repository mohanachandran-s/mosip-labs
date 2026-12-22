"""B215: committing the files a run tested keeps its record valid (EVD-026), as the git tree is the same. ARCH-REVIEW-FIXES
re-ran the build, 4,414 unit tests, the component tests and both API rigs (~45 min) after `git commit` of the tested
working tree, because the record was keyed by commit and uncommitted-diff digest."""
from __future__ import annotations

import json
import subprocess

from adlc import evidence, gitio


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _setup(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(tmp_path, "init", "-q", str(repo))
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
        _git(repo, "config", k, v)
    (repo / "A.java").write_text("class A {}\n")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "base")
    (repo / "A.java").write_text("class A { int x; }\n")              # the tested, uncommitted work
    (repo / "B.java").write_text("class B {}\n")
    log = tmp_path / "unit.log"
    log.write_text("Tests run: 3, Failures: 0\n")
    rec = {"kind": "unit", "exit_code": 0, "argv": ["mvn", "test"], "command": "mvn test", "repo": str(repo),
           "commit": _git(repo, "rev-parse", "HEAD"), "started_at": "2026-12-22T12:00:00Z", "log": str(log),
           "cwd": str(repo), "finished_at": "2026-12-22T12:05:00Z",
           "dirty_paths": gitio.dirty_paths(repo), "worktree_digest": gitio.worktree_digest(repo),
           "tree": gitio.worktree_tree(repo)}
    path = tmp_path / "unit.json"
    path.write_text(json.dumps(rec), encoding="utf-8")
    return repo, path


def _ids(res):
    return {f.rule_id: f.severity for f in res.findings}


def test_committing_the_tested_files_keeps_the_record(tmp_path):
    repo, path = _setup(tmp_path)
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "the work")
    res = evidence.run(str(path), str(repo))
    assert "EVD-026" in _ids(res) and "EVD-002" not in _ids(res), res.to_text()


def test_a_change_after_the_run_is_still_stale(tmp_path):
    repo, path = _setup(tmp_path)
    (repo / "A.java").write_text("class A { int y; }\n")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "the work, edited")
    res = evidence.run(str(path), str(repo))
    assert _ids(res).get("EVD-002") == "BLOCK" and "EVD-026" not in _ids(res)


def test_a_commit_that_leaves_a_tested_file_out_is_still_stale(tmp_path):
    repo, path = _setup(tmp_path)
    _git(repo, "add", "A.java"); _git(repo, "commit", "-qm", "only A")
    (repo / "B.java").unlink()                                           # B was tested, is not delivered
    res = evidence.run(str(path), str(repo))
    assert _ids(res).get("EVD-002") == "BLOCK"
