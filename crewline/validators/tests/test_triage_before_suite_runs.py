"""B124: a stack that fails before the suite runs can still go to FAILURE_TRIAGE."""
import json

from crewline import packets
from crewline.result import Result


def _setup(tmp_path, exit_code):
    repo = tmp_path / "svc"
    (repo / ".crewline").mkdir(parents=True)
    (repo / "api-test").mkdir()
    (repo / ".crewline" / "module.yaml").write_text("stack:\n  api_test: true\n", encoding="utf-8")
    task = tmp_path / "task"
    (task / "evidence").mkdir(parents=True)
    rec = {"command": "./run-local.sh init", "cwd": str(repo / "local-dev-setup"), "exit_code": exit_code,
           "started_at": "2026-12-07T05:30:00Z", "commit": "abc", "worktree_digest": "d", "log": "x.log"}
    (task / "evidence" / "system-tests.json").write_text(json.dumps(rec), encoding="utf-8")
    doc = {"task_type": "dependency-upgrade", "scope": {"repositories": [{"name": "svc", "path": str(repo)}]}}
    return str(task / "task-manifest.json"), doc


def ids(res):
    return {f.rule_id for f in res.findings}


def test_failed_stack_start_can_be_triaged(tmp_path):
    manifest, doc = _setup(tmp_path, 1)
    res = Result("t")
    packets._require_system_tests(manifest, doc, res, to_triage=True)
    assert "SYS-002" not in ids(res) and "SYS-006" not in ids(res)
    # leaving for QUALITY_GATE still needs the suite itself
    res = Result("t")
    packets._require_system_tests(manifest, doc, res)
    assert "SYS-002" in ids(res)


def test_triage_needs_a_failure(tmp_path):
    manifest, doc = _setup(tmp_path, 0)
    res = Result("t")
    packets._require_system_tests(manifest, doc, res, to_triage=True)
    assert "SYS-006" in ids(res)


def test_module_suite_runner_from_the_repo_root_counts(tmp_path):
    """B127: `./run-local.sh test` runs the api-test TestRig from the repository root."""
    from pathlib import Path
    from crewline import evidence, systest
    manifest, doc = _setup(tmp_path, 0)
    repo = tmp_path / "svc"
    (repo / "run-local.sh").write_text('cd "$ROOT/api-test" && mvn install\njava -jar api-test/target/rig.jar\n',
                                       encoding="utf-8")
    (repo / "build.sh").write_text("mvn -f partner/pom.xml test\n", encoding="utf-8")
    cmd = "bash -c ./run-local.sh init && ./run-local.sh test smokeAndRegression"
    rec = {"cwd": str(repo), "command": cmd, "report": str(repo / ".local/testrig/testng-report")}
    assert systest.ran_in(rec, str(repo), "api-test")
    assert not systest.ran_in({**rec, "report": "", "reports": []}, str(repo), "api-test")     # no TestNG report
    assert not systest.ran_in({**rec, "command": "bash build.sh"}, str(repo), "api-test")       # does not drive it
    Path(manifest).write_text(json.dumps(doc), encoding="utf-8")
    out = str(tmp_path / "task" / "evidence" / "system-tests.json")
    assert evidence._system_preflight(out, str(repo), cmd) == ""
    assert "SYS-002" in evidence._system_preflight(out, str(repo), "bash build.sh")
