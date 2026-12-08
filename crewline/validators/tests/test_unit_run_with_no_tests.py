"""B159: a unit run that exits 0 without running tests (Git Bash turned `cmd /c "<mvn ...>"` into an interactive cmd
that exited 0 in a second) is EVD-022 at run time and BLN-001 as a baseline."""
from __future__ import annotations

import json
import subprocess

from crewline import evidence, packets
from crewline.result import Result


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.txt").write_text("a", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "a"], cwd=repo, check=True)
    return repo


def test_zero_tests_blocks_and_baseline_refuses(tmp_path):
    repo = _repo(tmp_path)
    out = tmp_path / "evidence" / "baseline-unit.json"
    res = evidence.capture(str(repo), str(out), ["python", "-c", "print('Microsoft Windows banner')"], kind="unit",
                           role="baseline")
    assert any(f.rule_id == "EVD-022" for f in res.findings)
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec["cases"] == {"total": 0}
    r = Result("t")
    packets._baseline_unit(str(tmp_path / "task-manifest.json"), {}, r)
    assert any(f.rule_id == "BLN-001" and "0 tests" in f.message for f in r.findings)


def test_maven_counts_pass(tmp_path):
    repo = _repo(tmp_path)
    out = tmp_path / "evidence" / "unit.json"
    res = evidence.capture(str(repo), str(out),
                           ["python", "-c", "print('[INFO] Tests run: 2202, Failures: 0, Errors: 0, Skipped: 0')"],
                           kind="unit")
    assert not any(f.rule_id == "EVD-022" for f in res.findings)
    assert json.loads(out.read_text(encoding="utf-8"))["cases"]["total"] == 2202


def test_old_record_without_cases_is_counted_from_its_log(tmp_path):
    ev = tmp_path / "evidence"
    ev.mkdir()
    log = ev / "baseline-unit.log"
    rec = {"kind": "unit", "exit_code": 0, "log": str(log)}
    log.write_text("Microsoft Windows banner\n", encoding="utf-8")
    (ev / "baseline-unit.json").write_text(json.dumps(rec), encoding="utf-8")
    r = Result("t")
    packets._baseline_unit(str(tmp_path / "task-manifest.json"), {}, r)
    assert any(f.rule_id == "BLN-001" and "0 tests" in f.message for f in r.findings)
    log.write_text("[WARNING] Tests run: 2202, Failures: 0, Errors: 0, Skipped: 9\n", encoding="utf-8")
    r = Result("t")
    packets._baseline_unit(str(tmp_path / "task-manifest.json"), {}, r)
    assert not any(f.rule_id == "BLN-001" for f in r.findings)
