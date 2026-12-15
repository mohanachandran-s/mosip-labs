"""I120: a plan that runs the full suite after every batch costs the person minutes per batch (8-18 min each in
HOTLIST-INTO-ADMIN). PLN-001 warns when leaving IMPLEMENTATION_PLAN; targeted per batch, the full suite once."""
from __future__ import annotations

from pathlib import Path

from adlc import packets
from adlc.result import Result

EVERY = """# Plan
## 1. Batches
### A. Move the code
- Command: targeted `FooTest`.
### B. Wiring
- Exit: targeted green, full suite has 0 new failures.
### C. Tests to JUnit 5
- Then `full-C.json`.
### D. Security
- Exit: full suite green.
## 2. Scope
- the full suite runs in CI as well
"""

ONCE = """# Plan
### Batch 1: move
- targeted `FooTest`, context tests.
### Batch 2: security filter (shared code)
- targeted, then the full suite: it changes the filter chain.
### Batch 3: config
- targeted.
### Batch 4: docs
- full regression once, before DETERMINISTIC_VALIDATION.
"""


def _run(tmp_path, text):
    (tmp_path / "packets").mkdir()
    (tmp_path / "packets" / "IMPLEMENTATION_PLAN.md").write_text(text, encoding="utf-8")
    res = Result("t")
    packets._plan_test_cadence(str(tmp_path / "task-manifest.json"), res)
    return [f for f in res.findings if f.rule_id == "PLN-001"]


def test_batches_are_the_level_3_or_batch_headings_only():
    assert [(t[:2], full) for t, full in packets.plan_batches(EVERY)] == [
        ("A.", False), ("B.", True), ("C.", True), ("D.", True)]
    assert [full for _, full in packets.plan_batches(ONCE)] == [False, True, False, True]


def test_a_full_run_in_every_batch_warns(tmp_path):
    found = _run(tmp_path, EVERY)
    assert found and found[0].severity == "WARN" and "2 of 4" in found[0].message and "B, C" in found[0].message


def test_one_shared_code_batch_and_the_last_do_not_warn(tmp_path):
    assert not _run(tmp_path, ONCE)


def test_no_plan_or_a_short_plan_is_quiet(tmp_path):
    res = Result("t")
    packets._plan_test_cadence(str(tmp_path / "task-manifest.json"), res)
    assert not res.findings
    assert not _run(tmp_path, "### A. one\n- full suite\n### B. two\n- full suite\n")
