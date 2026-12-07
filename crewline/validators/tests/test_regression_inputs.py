"""B132-B134, from the MOSIP-45835 regression step:
B132 a crewline run record passed as --baseline/--candidate is read through the reports that run kept;
B133 a redirect elsewhere in a command that names the manifest is not a manifest write (GRD-004);
B134 a kept `testrig/` folder is read from testng-report/*full-report*.html, not the deep junit XMLs."""
from __future__ import annotations

import json

from crewline import guard, regression
from crewline.report import find_full_report


def _testrig(root, stamp, groups):
    """A kept TestRig copy: <root>/testrig/testng-report/<name>-full-report.html plus a junitreports/ tree."""
    rep = root / "testrig" / "testng-report"
    rep.mkdir(parents=True, exist_ok=True)
    body = "".join(f"<h3>{s} — {st}</h3>" + "".join(f"<td>{u}</td><td>desc</td>" for u in uids)
                   for (s, st), uids in groups.items())
    name = f"mosip-local-pms-{stamp}-full-report_T-3.html"
    (rep / name).write_text(f"<html><body>{body}</body></html>", encoding="utf-8")
    (rep / "junitreports").mkdir(exist_ok=True)
    (rep / "junitreports" / "TEST-x.xml").write_text("<testsuite/>", encoding="utf-8")
    return rep / name


def _record(path, kept_files, report_dir):
    path.write_text(json.dumps({"argv": ["bash"], "kind": "system", "report": str(report_dir),
                                "reports": [str(f) for f in kept_files]}), encoding="utf-8")
    return str(path)


BASE = {("A", "Passed"): ["TC_p_A_01", "TC_p_A_02", "TC_p_A_03"]}
BRANCH = {("A", "Passed"): ["TC_p_A_01", "TC_p_A_03"], ("A", "Failed"): ["TC_p_A_02"]}


def test_kept_testrig_folder_reads_the_full_report(tmp_path):
    html = _testrig(tmp_path / "base", "2026-12-07_14-33", BASE)
    assert find_full_report(tmp_path / "base" / "testrig") == html


def test_run_records_are_read_through_their_kept_reports(tmp_path):
    b = _testrig(tmp_path / "reports" / "system-tests-base", "2026-12-07_14-33", BASE)
    _testrig(tmp_path / "reports" / "system-tests", "2026-12-01_10-54", BASE)        # an older run kept alongside
    c = _testrig(tmp_path / "reports" / "system-tests", "2026-12-07_14-18", BRANCH)
    base = _record(tmp_path / "system-tests-base.json", [b, b.parent / "junitreports" / "TEST-x.xml"], tmp_path)
    cand = _record(tmp_path / "system-tests.json", [c, c.parent / "junitreports" / "TEST-x.xml"], tmp_path)
    res = regression.run(base, cand)
    assert res.status == "FAIL"
    assert res.inputs["candidate_report"] == c.name
    assert "REG-001" in {f.rule_id for f in res.findings}


def test_a_cucumber_json_is_still_a_report(tmp_path):
    p = tmp_path / "cucumber.json"
    p.write_text("[]", encoding="utf-8")
    assert regression.from_record(str(p)) == str(p)


def test_redirect_to_elsewhere_is_not_a_manifest_write():
    m = ".crewline-work/tasks/T/task-manifest.json"
    assert guard.classify_shell(f"crewline regression --manifest {m} --out e/full-regression.json > C:/tmp/reg.out 2>&1") \
        != "deny_manifest"
    assert guard.classify_shell(f"cat {m} | jq .current_state > /tmp/state.txt") != "deny_manifest"


def test_writes_into_the_manifest_are_still_refused():
    m = ".crewline-work/tasks/T/task-manifest.json"
    for c in (f"echo {{}} > {m}", f"jq . x | tee {m}", f"Get-Content x | Set-Content -Path {m}",
              f"python -c \"json.dump(d, open('{m}','w'))\"", f"sed -i s/a/b/ {m}", f"jq . {m} > $OUT"):
        assert guard.classify_shell(c) == "deny_manifest", c
