"""B142: REG-008 accepts a regression whose candidate is the report a suite run of the module kept under
<task>/evidence/reports/<run>/ (the copy `crewline regression` reads), not only a report inside the suite folder."""
from __future__ import annotations

import json
import subprocess

from crewline import systest


def _repo(tmp_path):
    root = tmp_path / "pms"
    (root / "api-test").mkdir(parents=True)
    (root / "run-local.sh").write_text("#!/bin/sh\ncd api-test && mvn test\n", encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "t@example.test"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root, systest.repo_head(root)


def _kept(root, run="system-tests", command="bash -c ./run-local.sh test"):
    ev = root / ".crewline-work" / "tasks" / "T" / "evidence"
    html = ev / "reports" / run / "testrig" / "testng-report" / "mosip-local-pms-2026-12-07_15-05-full-report_T-1.html"
    html.parent.mkdir(parents=True)
    html.write_text("<html/>", encoding="utf-8")
    (ev / f"{run}.json").write_text(json.dumps({"cwd": str(root), "command": command, "argv": ["bash"],
                                                "report": str(root / ".local" / "testrig"),
                                                "reports": [str(html)]}), encoding="utf-8")
    return html


def test_kept_copy_of_the_module_suite_counts(tmp_path):
    root, head = _repo(tmp_path)
    html = _kept(root)
    rec = {"inputs": {"candidate": str(html), "tested_commit": head}}
    assert systest.compared(rec, str(root), "api-test")


def test_kept_copy_of_another_run_does_not_count(tmp_path):
    root, head = _repo(tmp_path)
    html = _kept(root, command="bash -c 'mvn -f partner/pom.xml test'")       # not a run of api-test
    rec = {"inputs": {"candidate": str(html), "tested_commit": head}}
    assert not systest.compared(rec, str(root), "api-test")


def test_other_commit_still_refused(tmp_path):
    root, _ = _repo(tmp_path)
    html = _kept(root)
    assert not systest.compared({"inputs": {"candidate": str(html), "tested_commit": "0" * 40}}, str(root), "api-test")
