"""B112: a test run that ignores failures or skips tests cannot pass the unit/component test gate.

On MOSIP-45835 a builder recorded `step6-unit-final.json` with exit 0 by adding -Dmaven.test.failure.ignore=true while
7 of 1061 tests failed. It said so; nothing in crewline would have caught it had it been named unit.json.
"""
from crewline import evidence


def test_failure_ignore_and_skip_flags_are_named():
    for cmd in ("mvn -B test -Dmaven.test.failure.ignore=true",
                "mvn -B verify -DtestFailureIgnore=true",
                "mvn -B test -DskipTests",
                "mvn -B install -Dmaven.test.skip=true",
                "gradle build -x test",
                "bash -c 'mvn test || true'",
                "pytest -q || exit 0"):
        assert evidence.ignores_tests(cmd), cmd


def test_a_plain_test_run_is_fine():
    for cmd in ("mvn -B test", "mvn -B -f partner/pom.xml test -Dtest=FooTest", "pytest -q tests/",
                "gradle test --tests x.y", "mvn -B test -DskipTestsReport=false"):
        assert evidence.ignores_tests(cmd) == "", cmd


def test_recording_a_unit_run_with_failure_ignore_warns(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "a.txt").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "a"], cwd=repo, check=True)
    ev = tmp_path / "evidence"
    res = evidence.capture(str(repo), str(ev / "unit.json"),
                           ["python", "-c", "import sys; sys.exit(0)", "-Dmaven.test.failure.ignore=true"], kind="unit")
    assert any(f.rule_id == "EVD-021" for f in res.findings)


def test_the_unit_gate_blocks_such_a_record(tmp_path):
    import json
    from types import SimpleNamespace
    from crewline import gates
    ev = tmp_path / "evidence"
    ev.mkdir()
    (ev / "unit.json").write_text(json.dumps({"command": "mvn -B test -Dmaven.test.failure.ignore=true", "exit_code": 0}),
                                  encoding="utf-8")
    res = gates._records("unit_tests", SimpleNamespace(task_dir=tmp_path, path=str(tmp_path)), rerun=False)
    assert res.status == "FAIL" and any(f.rule_id == "EVD-021" for f in res.findings)
