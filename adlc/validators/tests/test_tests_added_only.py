"""I160: a test file that only gained tests passes strict mode (TIN-012, not TIN-005) and is accepted into the freeze
without a test_change, so a reviewer's extra tests need no approval and a later addition voids nothing. B214: a
test_change records its --target files even beside a free-text --scope, and --rule TIN-009 records test_change.

ARCH-REVIEW-FIXES asked the person three times for the same five files: once voided by a later added test, once lost
because --scope (free text) won over --target.
"""
from __future__ import annotations

import json
import subprocess

from adlc import records, task, test_integrity
from adlc.__main__ import main
from adlc.test_integrity import adds_only

T = "src/test/java/x/ATest.java"
BASE = """package x;

import org.junit.jupiter.api.Test;

class ATest {
    @Test
    void one() {
        assertEquals(1, f());
    }
}
"""
ADDED = """package x;

import org.junit.jupiter.api.Test;
import java.util.List;

class ATest {
    @Test
    void one() {
        assertEquals(1, f());
    }

    @Test
    void two() {
        assertEquals(2, g(List.of()));
    }

    private int g(List<String> xs) { return 2; }
}
"""


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _repo(tmp_path, text=BASE):
    repo = tmp_path / "r"
    (repo / "src/test/java/x").mkdir(parents=True)
    (repo / T).write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "base"]):
        _git(repo, *args)
    return repo


def _manifest(tmp_path, kind="refactor"):
    path = tmp_path / "task-manifest.json"
    path.write_text(json.dumps(task.skeleton("t-add", kind)), encoding="utf-8")
    return path


def test_added_test_is_seen_as_added_only():
    assert adds_only(BASE, ADDED, T) == ["two"]


def test_an_edit_inside_an_existing_test_is_not():
    changed = BASE.replace("assertEquals(1, f());", "assertEquals(1, f());\n        reset();")
    assert adds_only(BASE, changed, T) == []
    assert adds_only(BASE, BASE.replace("1, f()", "2, f()"), T) == []


def test_added_setup_or_mock_bean_is_not():
    """A new @BeforeEach or @MockBean changes how the existing tests run."""
    for extra in ("    @BeforeEach\n    void init() { x = 1; }\n", "    @MockBean\n    Repo repo;\n"):
        text = ADDED.replace("    private int g", extra + "    private int g")
        assert adds_only(BASE, text, T) == []


def test_python_added_test_and_one_inside_a_function():
    old = "def test_a():\n    assert f() == 1\n"
    assert adds_only(old, old + "\n\ndef test_b():\n    assert f() == 1\n", "tests/test_x.py") == ["test_b"]
    inside = "def test_a():\n    assert f() == 1\n    assert g() == 2\n"
    assert adds_only(old, inside, "tests/test_x.py") == []


def test_strict_mode_reports_added_tests_as_info_not_tin005(tmp_path):
    repo = _repo(tmp_path)
    (repo / T).write_text(ADDED, encoding="utf-8")
    res = test_integrity.run(str(repo), "HEAD", strict=True)
    ids = [f.rule_id for f in res.findings]
    assert "TIN-005" not in ids and "TIN-012" in ids and res.status == "PASS"
    (repo / T).write_text(ADDED.replace("1, f()", "3, f()"), encoding="utf-8")
    res = test_integrity.run(str(repo), "HEAD", strict=True)
    assert "TIN-005" in [f.rule_id for f in res.findings]          # a changed expected value still blocks


def test_an_addition_after_the_freeze_needs_no_test_change(tmp_path):
    """The freeze keeps the accepted text of an uncommitted test, so a later addition is compared against it."""
    repo = _repo(tmp_path)
    (repo / T).write_text(BASE.replace("class ATest {", "class ATest {\n    // moved"), encoding="utf-8")
    m = _manifest(tmp_path, "feature")
    assert test_integrity.run(str(repo), "HEAD", manifest_path=str(m)).status == "PASS"     # frozen, uncommitted
    accepted = (repo / T).read_text(encoding="utf-8")
    (repo / T).write_text(accepted.replace("    }\n}\n", "    }\n\n    @Test\n    void two() {\n"
                                           "        assertEquals(2, f());\n    }\n}\n"), encoding="utf-8")
    res = test_integrity.run(str(repo), "HEAD", manifest_path=str(m))
    assert res.status == "PASS", [f.message for f in res.findings]
    assert any(f.rule_id == "TIN-011" and "tests added only (two)" in f.message for f in res.findings)
    (repo / T).write_text((repo / T).read_text(encoding="utf-8").replace("2, f()", "5, f()"), encoding="utf-8")
    res = test_integrity.run(str(repo), "HEAD", manifest_path=str(m))
    assert "TIN-009" in [f.rule_id for f in res.findings]          # changing the added test is an edit again


def test_target_wins_over_free_text_scope(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = _manifest(tmp_path, "feature")
    other = "src/test/java/x/BTest.java"
    assert main(["approval", "add", "--manifest", str(m), "--for", "test_change", "--target", f"{T},{other}",
                 "--scope", "ARCH-REVIEW-FIXES review round 1", "--approver", "mohan", "--reason", "tests added"]) == 0
    recs = [a for a in json.loads(m.read_text(encoding="utf-8"))["approvals"] if a["action"] == "test_change"]
    assert [r["scope"] for r in recs] == [T, other]
    assert recs[0]["note"] == "ARCH-REVIEW-FIXES review round 1"


def test_free_text_scope_alone_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = _manifest(tmp_path, "feature")
    res = records.approval_add(str(m), "test_change", "mohan", "tests added", "review round 1 test files")
    assert res.status == "FAIL" and any(f.rule_id == "REC-001" and "--target" in f.remediation for f in res.findings)


def test_rule_tin009_records_test_changes(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = _manifest(tmp_path, "feature")
    assert main(["approval", "add", "--manifest", str(m), "--rule", "TIN-009", "--target", T,
                 "--approver", "mohan", "--reason", "tests added"]) == 0
    recs = [a for a in json.loads(m.read_text(encoding="utf-8"))["approvals"] if a["action"] == "test_change"]
    assert [r["scope"] for r in recs] == [T]
