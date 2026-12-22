"""I155: a refactor's baseline unit run is reused from an earlier passing full run of the same files, not re-run
(ARCH-REVIEW-FIXES re-ran the whole suite, 20-30 minutes, on the commit SYNCDATA-INTO-ADMIN had just tested)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from adlc import gitio, packets
from adlc.result import Result

POM = "<project><modules><module>svc</module>{extra}</modules></project>\n"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path, old_is_module=False):
    repo = tmp_path / "repo"
    (repo / "svc").mkdir(parents=True)
    (repo / "old").mkdir()
    _git(tmp_path, "init", "-q", str(repo))
    _git(repo, "config", "user.email", "t@t"); _git(repo, "config", "user.name", "t")
    _git(repo, "config", "core.autocrlf", "false")
    (repo / "pom.xml").write_text(POM.format(extra="<module>old</module>" if old_is_module else ""))
    (repo / "svc" / "A.java").write_text("class A {}\n")
    (repo / "old" / "B.java").write_text("class B {}\n")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "base0")
    return repo


def _record(tasks, repo, name="unit.json", argv=("mvn", "-B", "test"), tree=True, task="SYNC"):
    ev = tasks / task / "evidence"
    ev.mkdir(parents=True, exist_ok=True)
    rec = {"kind": "unit", "exit_code": 0, "argv": list(argv), "command": " ".join(argv), "cases": {"total": 12},
           "commit": _git(repo, "rev-parse", "HEAD"), "started_at": "2026-12-21T05:57:43Z", "repo": str(repo),
           "dirty_paths": gitio.dirty_paths(repo), "worktree_digest": gitio.worktree_digest(repo), "log": ""}
    if tree:
        rec["tree"] = gitio.worktree_tree(repo)
    (ev / name).write_text(json.dumps(rec), encoding="utf-8")


def _check(tasks, repo, base):
    (tasks / "NEXT").mkdir(parents=True, exist_ok=True)
    m = tasks / "NEXT" / "task-manifest.json"
    doc = {"task_type": "refactor", "scope": {"base_commit": base, "repositories": [{"path": str(repo)}]}}
    m.write_text(json.dumps(doc), encoding="utf-8")
    res = Result("t")
    packets._baseline_unit(str(m), doc, res)
    return {f.rule_id for f in res.findings if f.severity == "BLOCK"}, [f for f in res.findings if f.rule_id == "BLN-002"]


def _commit_the_work(repo, delete_old=True):
    if delete_old:
        _git(repo, "rm", "-rq", "old")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "the work")
    return _git(repo, "rev-parse", "HEAD")


def test_the_tree_id_is_the_commits_tree_and_leaves_the_index_alone(tmp_path):
    repo = _repo(tmp_path)
    (repo / "svc" / "A.java").write_text("class A { int x; }\n")
    (repo / "svc" / "New.java").write_text("class New {}\n")
    tree = gitio.worktree_tree(repo)
    assert _git(repo, "diff", "--cached", "--name-only") == ""          # nothing staged by the hash
    assert "?? svc/New.java" in _git(repo, "status", "--short")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "c")
    assert tree == _git(repo, "rev-parse", "HEAD^{tree}")


def test_an_uncommitted_run_later_committed_is_the_baseline(tmp_path):
    repo, tasks = _repo(tmp_path), tmp_path / "tasks"
    (repo / "svc" / "A.java").write_text("class A { int x; }\n")
    _record(tasks, repo)                                   # the full run on the uncommitted work, old/ still on disk
    base = _commit_the_work(repo)                          # commit it, deleting old/ (not a module)
    blocks, info = _check(tasks, repo, base)
    assert not blocks and info and "not a module" in info[0].message
    out = json.loads((tasks / "NEXT" / "evidence" / "baseline-unit.json").read_text(encoding="utf-8"))
    assert out["commit"] == base and out["reused_from"].endswith("unit.json") and out["role"] == "baseline"


def test_a_built_file_that_differs_still_needs_a_run(tmp_path):
    repo, tasks = _repo(tmp_path), tmp_path / "tasks"
    (repo / "svc" / "A.java").write_text("class A { int x; }\n")
    _record(tasks, repo)
    (repo / "svc" / "A.java").write_text("class A { int y; }\n")       # committed content is not what was tested
    base = _commit_the_work(repo)
    assert "BLN-001" in _check(tasks, repo, base)[0]


def test_deleting_a_real_module_still_needs_a_run(tmp_path):
    repo, tasks = _repo(tmp_path, old_is_module=True), tmp_path / "tasks"
    _record(tasks, repo)
    (repo / "pom.xml").write_text(POM.format(extra=""))
    base = _commit_the_work(repo)
    assert "BLN-001" in _check(tasks, repo, base)[0]


def test_a_targeted_run_or_an_old_record_is_never_the_baseline(tmp_path):
    repo, tasks = _repo(tmp_path), tmp_path / "tasks"
    base = _git(repo, "rev-parse", "HEAD")
    _record(tasks, repo, argv=("mvn", "test", "-Dtest=FooTest"))
    assert "BLN-001" in _check(tasks, repo, base)[0]
    _record(tasks, repo, name="old.json", tree=False)                # before 1.7.0: no tree id
    assert "BLN-001" in _check(tasks, repo, base)[0]
    _record(tasks, repo, name="full.json")
    assert not _check(tasks, repo, base)[0]


def test_a_short_base_hash_matches_the_records_full_commit(tmp_path):
    """B212: scope.base_commit 8226a8eb8c blocked a passing baseline recorded with the full id."""
    tasks = tmp_path / "tasks"
    (tasks / "T" / "evidence").mkdir(parents=True)
    full = "8226a8eb8c" + "0" * 30
    rec = {"kind": "unit", "exit_code": 0, "cases": {"total": 4401}, "commit": full}
    (tasks / "T" / "evidence" / "baseline-unit.json").write_text(json.dumps(rec), encoding="utf-8")
    for base, blocked in (("8226a8eb8c", False), (full, False), ("1234567abc", True)):
        doc = {"task_type": "refactor", "scope": {"base_commit": base, "repositories": []}}
        res = Result("t")
        packets._baseline_unit(str(tasks / "T" / "task-manifest.json"), doc, res)
        assert ("BLN-001" in {f.rule_id for f in res.findings if f.severity == "BLOCK"}) is blocked
