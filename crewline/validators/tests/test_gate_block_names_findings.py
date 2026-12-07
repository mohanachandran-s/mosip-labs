"""B135: a blocking gate names the findings that block it and their own fix, so one `gates refresh` is enough."""
from __future__ import annotations

from pathlib import Path

from crewline import gates
from crewline.result import BLOCK, WARN, Result


def _items():
    one = Result("test-integrity")
    one.add("TIN-009", BLOCK, "test changed after it was accepted: src/test/java/ATest.java", path="src/test/java/ATest.java",
            remediation="a person approves this test change: crewline approval add --for test_change --target "
                        "src/test/java/ATest.java --reason \"<why>\" --approver <person>")
    one.add("TIN-003", BLOCK, "assertions 124 -> 123", path="src/test/java/BTest.java")
    one.add("TIN-006", WARN, "expected-exception declarations changed", path="src/test/java/BTest.java")
    return [(None, one.finish())]


def test_block_lists_the_findings_with_paths_once():
    text = gates._first_blocks(_items())
    assert "TIN-009: test changed after it was accepted: src/test/java/ATest.java" in text
    assert text.count("ATest.java") == 1
    assert "TIN-003 src/test/java/BTest.java: assertions 124 -> 123" in text
    assert "TIN-006" not in text                                  # a warning does not block


def test_fix_carries_the_finding_remediation_and_the_record():
    fix = gates._block_fix(_items(), "evidence/gates/test_integrity.json")
    assert "crewline approval add --for test_change" in fix
    assert "evidence/gates/test_integrity.json" in fix
    assert "exception" in fix


def test_tin009_has_a_fix_line():
    src = Path(gates.__file__).with_name("test_integrity.py").read_text(encoding="utf-8")
    assert src.count("--for test_change --target {path}") == 2
