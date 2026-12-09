"""B165: `approval add --for test_change --target <file>` (TIN-009's own remediation) records the file as the scope.

PMS-INTO-ADMIN typed the remediation as given; the CLI dropped --target and saved scope "", which TIN-009 never honours.
"""
from __future__ import annotations

import json

from crewline import records, task
from crewline.__main__ import main
from crewline.test_integrity import _named

FILE = "pms/src/test/java/io/mosip/pms/PartnerServiceControllerTest.java"


def _manifest(tmp_path):
    path = tmp_path / "task-manifest.json"
    path.write_text(json.dumps(task.skeleton("t-tc", "feature")), encoding="utf-8")
    return path


def _test_changes(path):
    return [a for a in json.loads(path.read_text(encoding="utf-8")).get("approvals") or []
            if a.get("action") == "test_change"]


def test_target_names_the_file_and_clears_tin009(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    path = _manifest(tmp_path)
    assert main(["approval", "add", "--manifest", str(path), "--for", "test_change", "--target", FILE,
                 "--approver", "mohan", "--reason", "follow the bean rename"]) == 0
    recs = _test_changes(path)
    assert [r["scope"] for r in recs] == [FILE]
    assert _named(json.loads(path.read_text(encoding="utf-8")), FILE, {FILE: "x"})


def test_test_change_without_a_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    path = _manifest(tmp_path)
    res = records.approval_add(str(path), "test_change", "mohan", "a yes with no file", "")
    assert res.status == "FAIL" and any(f.rule_id == "REC-001" and "--target" in f.message for f in res.findings)
    assert _test_changes(path) == []


def test_another_file_still_blocks(tmp_path, monkeypatch):
    """The record covers the file it names, not a different changed test."""
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    path = _manifest(tmp_path)
    assert main(["approval", "add", "--manifest", str(path), "--for", "test_change", "--target", FILE,
                 "--approver", "mohan", "--reason", "follow the bean rename"]) == 0
    other = "pms/src/test/java/io/mosip/pms/OtherTest.java"
    assert not _named(json.loads(path.read_text(encoding="utf-8")), other, {FILE: "x", other: "y"})


def test_tin005_names_the_rule_approval():
    """I87: the strict block says how it is cleared, so the agent does not read test_integrity.py."""
    from pathlib import Path
    from crewline import test_integrity
    src = Path(test_integrity.__file__).read_text(encoding="utf-8")
    assert "approval add --rule TIN-005 --target {path}" in src


def test_first_clean_pass_says_it_froze_the_tests(tmp_path):
    """I89: the freeze is reported (TIN-010 INFO); only the first clean pass freezes."""
    import subprocess
    from crewline import test_integrity

    repo = tmp_path / "r"
    (repo / "src/test/java/x").mkdir(parents=True)
    (repo / "src/test/java/x/ATest.java").write_text("class ATest {}\n", encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    m = _manifest(tmp_path)
    first = test_integrity.run(str(repo), "HEAD", manifest_path=str(m))
    assert first.status == "PASS"
    info = [f for f in first.findings if f.rule_id == "TIN-010"]
    assert info and "1 file(s)" in info[0].message and "--for test_change --target" in info[0].remediation
    again = test_integrity.run(str(repo), "HEAD", manifest_path=str(m))
    assert not [f for f in again.findings if f.rule_id == "TIN-010"]
