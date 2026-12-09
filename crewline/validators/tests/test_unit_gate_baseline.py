"""B168: the unit gate needs the whole suite. Maven module totals are summed, and a unit record that ran fewer tests
than baseline-unit.json blocks (EVD-023)."""
from __future__ import annotations

import json
from pathlib import Path

from crewline import evidence, gates
from crewline.result import Result

MODULE = ("[INFO] Running a.BTest\n[INFO] Tests run: 9, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 1.0 s -- in a.BTest\n"
          "[INFO] Results:\n[INFO] \n[{lvl}] Tests run: {n}, Failures: {f}, Errors: {e}, Skipped: {s}\n")


def _log(path: Path, *modules: tuple[int, int, int, int]) -> Path:
    text = "".join(MODULE.format(lvl="ERROR" if f or e else "INFO", n=n, f=f, e=e, s=s) for n, f, e, s in modules)
    path.write_text(text, encoding="utf-8")
    return path


def test_maven_modules_are_summed(tmp_path):
    counts = evidence.case_counts(_log(tmp_path / "u.log", (2202, 0, 0, 9), (1068, 0, 0, 2), (34, 0, 0, 0), (4, 0, 0, 0)), None)
    assert counts["total"] == 3308 and counts["skipped"] == 11 and counts["modules"] == 4
    colored = "\x1b[1;31m[ERROR]\x1b[m Tests run: 5, Failures: 1, Errors: 2, Skipped: 0\n"
    (tmp_path / "c.log").write_text(colored, encoding="utf-8")
    assert evidence.case_counts(tmp_path / "c.log", None) == {"total": 5, "passed": 2, "failed": 3, "skipped": 0, "modules": 1}


def _record(folder: Path, name: str, log: Path, **extra) -> Path:
    rec = {"repo": str(folder), "command": "mvn test", "log": str(log), "kind": "unit", **extra}
    p = folder / name
    p.write_text(json.dumps(rec), encoding="utf-8")
    return p


def test_a_targeted_run_does_not_satisfy_the_unit_gate(tmp_path):
    _record(tmp_path, "baseline-unit.json", _log(tmp_path / "baseline-unit.log", (2202, 0, 0, 9), (1106, 0, 0, 2)),
            role="baseline")
    targeted = _record(tmp_path, "unit-b12.json", _log(tmp_path / "unit-b12.log", (47, 0, 0, 0)))
    res = Result("unit_tests")
    gates._below_baseline(tmp_path, targeted, res)
    hit = [f for f in res.findings if f.rule_id == "EVD-023"]
    assert hit and "47" in hit[0].message and "3308" in hit[0].message and "targeted-<batch>.json" in hit[0].remediation

    full = _record(tmp_path, "unit-b13.json", _log(tmp_path / "unit-b13.log", (2202, 0, 0, 9), (1120, 0, 0, 2)))
    res = Result("unit_tests")
    gates._below_baseline(tmp_path, full, res)
    assert not res.findings                                    # the whole suite plus new tests passes


def test_no_baseline_or_another_repo_is_not_compared(tmp_path):
    run = _record(tmp_path, "unit.json", _log(tmp_path / "unit.log", (3, 0, 0, 0)))
    res = Result("unit_tests")
    gates._below_baseline(tmp_path, run, res)
    assert not res.findings
    _record(tmp_path, "baseline-unit.json", _log(tmp_path / "baseline-unit.log", (100, 0, 0, 0)), role="baseline",
            repo=str(tmp_path / "other"))
    gates._below_baseline(tmp_path, run, res)
    assert not res.findings


def test_maven_log_beats_partial_reports(tmp_path):
    """The full run's kept reports held 2993 of 3437 cases; the record's `cases` must match Maven's summaries."""
    log = _log(tmp_path / "u.log", (2226, 0, 0, 9), (1160, 0, 0, 2))
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "TEST-a.xml").write_text('<testsuite tests="2000" failures="0" errors="0" skipped="0"/>', encoding="utf-8")
    assert evidence.case_counts(log, str(reports))["total"] == 3386
    plain = tmp_path / "p.log"
    plain.write_text("no maven here\n", encoding="utf-8")
    assert evidence.case_counts(plain, str(reports))["total"] == 2000      # no Maven summary: the XML still counts
