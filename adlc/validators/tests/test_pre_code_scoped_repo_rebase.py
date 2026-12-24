"""B229: no source change before IMPLEMENTATION. B230: a task's other repository is guarded. B231: a worktree task
records a new base after its branch moves."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from adlc import guard, hook, task
from adlc.result import Result

A = {"approver": "Mohanachandran S", "reason": "r", "scope": "s", "timestamp": "2026-12-24T00:00:00Z"}


def _git(*a):
    return subprocess.run(["git", *a], check=True, capture_output=True, text=True).stdout


def _repo(r: Path) -> str:
    (r / "src/main/java").mkdir(parents=True)
    (r / "src/test/java").mkdir(parents=True)
    _git("init", "-q", str(r))
    (r / "src/main/java/A.java").write_text("class A {}\n", encoding="utf-8")
    _git("-C", str(r), "add", ".")
    _git("-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    return _git("-C", str(r), "rev-parse", "HEAD").strip()


def _doc(state: str, repo: Path, ttype: str = "feature") -> dict:
    return {"task_id": "T1", "task_type": ttype, "current_state": state, "approvals": [],
            "scope": {"repositories": [{"name": "r", "path": repo.as_posix(), "role": "primary"}]}}


def test_pre_code_refuses_source_before_implementation_only():
    d = _doc("INTAKE", Path("."))
    assert guard.pre_code(d, "src/main/java/A.java")                                # the real problem blocks
    assert guard.pre_code(d, "src/test/java/ATest.java")
    assert not guard.pre_code(d, ".adlc-work/tasks/T1/packets/plan.md")
    d["current_state"] = "TESTCASE_DESIGN"
    assert not guard.pre_code(d, "src/test/java/ATest.java")                        # tests are designed here
    assert guard.pre_code(d, "src/main/java/A.java")
    for state in ("IMPLEMENTATION", "QUALITY_GATE"):
        d["current_state"] = state
        assert not guard.pre_code(d, "src/main/java/A.java")


def test_a_write_and_a_shell_change_at_intake_are_refused_once(tmp_path):
    r = tmp_path / "r"
    _repo(r)
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps(_doc("INTAKE", r)), encoding="utf-8")
    res = guard.check_write(str(r / "src/main/java/A.java"), str(m), str(r))
    assert any(f.rule_id == "GRD-024" for f in res.findings)
    (r / "src/main/java/A.java").write_text("class A { int x; }\n", encoding="utf-8")
    first = guard.post_shell(str(m), str(r))
    assert [f for f in first.findings if f.rule_id == "GRD-024"]
    again = guard.post_shell(str(m), str(r))
    assert not [f for f in again.findings if f.rule_id == "GRD-024"]                 # reported once, not each call
    m.write_text(json.dumps(_doc("IMPLEMENTATION", r)), encoding="utf-8")
    assert not [f for f in guard.check_write(str(r / "src/main/java/A.java"), str(m), str(r)).findings
                if f.rule_id == "GRD-024"]


def test_a_command_in_the_tasks_other_repository_keeps_the_project_rails(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / ".adlc").mkdir(parents=True)
    _git("init", "-q", str(proj))
    other = tmp_path / "mosip-config"
    other.mkdir()
    _git("init", "-q", str(other))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(proj))
    assert Path(hook._rails_cwd(str(other))) == proj
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")
    assert hook._rails_cwd(str(other)) == str(other)                               # no module anywhere: no rails


def test_a_worktree_task_records_a_new_base_only_on_its_ancestry(tmp_path):
    r = tmp_path / "r"
    old = _repo(r)
    (r / "src/main/java/B.java").write_text("class B {}\n", encoding="utf-8")
    _git("-C", str(r), "add", ".")
    _git("-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "round 2")
    new = _git("-C", str(r), "rev-parse", "HEAD").strip()
    m = tmp_path / "task-manifest.json"
    d = _doc("IMPLEMENTATION_REVIEW", r, "review-round")
    d["scope"]["repositories"][0]["baseline_commit"] = old
    m.write_text(json.dumps(d), encoding="utf-8")
    res = task._rebase_record(m, d, r, new, Result("task"))
    assert any(f.rule_id == "TSK-002" for f in res.findings)                         # needs the base_branch approval
    d["approvals"].append(dict(A, action="base_branch"))
    _git("-C", str(r), "checkout", "-q", "-b", "side", old)
    res = task._rebase_record(m, d, r, new, Result("task"))
    assert any(f.rule_id == "TSK-002" and "ancestor" in f.message for f in res.findings)   # not on the branch
    assert d["scope"]["repositories"][0]["baseline_commit"] == old
    _git("-C", str(r), "checkout", "-q", new)
    res = task._rebase_record(m, d, r, new, Result("task"))
    saved = json.loads(m.read_text(encoding="utf-8"))["scope"]["repositories"][0]
    assert saved["baseline_commit"] == new and saved["base_history"][0]["from"] == old


def test_a_build_record_without_kind_reads_only_its_module(tmp_path):
    """B232: build.json recorded without --kind still ignores a root `.adlc/` change; a module source change blocks."""
    from adlc import evidence
    rec = {"argv": ["mvn", "-B", "-f", "admin/pom.xml", "verify"], "cwd": str(tmp_path),
           "log": str(tmp_path / "evidence/build.log")}
    assert evidence.kind_from_name("evidence/build.json") == "build"
    assert evidence.kind_from_name("evidence/unit-pms.json") == "unit"
    assert evidence.kind_from_name("evidence/fix-proof.json") is None
    r = tmp_path
    _git("init", "-q", str(r))
    assert evidence.input_root(rec, str(r)) == "admin"
    rec["log"] = str(tmp_path / "evidence/rig.log")
    assert evidence.input_root(rec, str(r)) == ""                                   # unknown kind: whole repository


def test_the_commit_rule_is_said_at_session_start_and_before_commit_pr():
    """I188: sessions proposed a Co-Authored-By trailer; the rule is now said where the commit is prepared."""
    from adlc import manifest
    assert "no Co-authored-by" in hook.SESSION_CONTEXT and "no Co-authored-by" in hook.PLUGIN_RAILS
    assert "git commit -s" in manifest.COMMIT_LINE and "GRD-010" in manifest.COMMIT_LINE


def test_a_co_authored_trailer_in_a_message_file_is_refused(tmp_path):
    """B233: `git commit -F msg.txt` with the trailer in the file was let through."""
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps(_doc("COMMIT_PR", tmp_path, "review-round")), encoding="utf-8")
    msg = tmp_path / "msg.txt"
    msg.write_text("[#1] x\n\nSigned-off-by: A <a@b>\nCo-Authored-By: Claude <noreply@anthropic.com>\n", encoding="utf-8")
    res = guard.check_shell(f'git commit -q -F "{msg.as_posix()}"; git status -sb', str(m))
    assert any(f.rule_id == "GRD-010" for f in res.findings)              # the trailer in the file is refused
    assert not guard.has_signoff("git commit -q -m x; git status -sb")         # another command's -sb is not -s
    assert guard.has_signoff(f'git commit -q -F "{msg.as_posix()}"')           # the file's Signed-off-by line counts
    msg.write_text("[#1] x\n\nSigned-off-by: A <a@b>\n", encoding="utf-8")
    assert not any(f.rule_id == "GRD-010" for f in guard.check_shell(f'git commit -q -F "{msg.as_posix()}"', str(m)).findings)


def test_a_maven_run_in_a_linked_worktree_skips_git_commit_id(tmp_path):
    """I190: the git-commit-id plugin cannot read a linked worktree; the flag is added only there and only when used."""
    from adlc import evidence
    r = tmp_path / "main"
    r.mkdir()
    _git("init", "-q", str(r))
    (r / "pom.xml").write_text("<project><plugin>git-commit-id-maven-plugin</plugin></project>\n", encoding="utf-8")
    _git("-C", str(r), "add", ".")
    _git("-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    wt = tmp_path / "wt"
    _git("-C", str(r), "worktree", "add", "-q", str(wt))
    cmd, note = evidence._worktree_commit_id(["mvn", "-B", "verify"], str(wt))
    assert cmd == ["mvn", "-Dmaven.gitcommitid.skip=true", "-B", "verify"] and note
    assert evidence._worktree_commit_id(["mvn", "-B", "verify"], str(r)) == (["mvn", "-B", "verify"], "")   # main clone
    kept = ["mvn", "-Dmaven.gitcommitid.skip=true", "verify"]
    assert evidence._worktree_commit_id(kept, str(wt))[0] == kept                                     # not twice
    assert evidence._worktree_commit_id(["npm", "test"], str(wt))[0] == ["npm", "test"]
