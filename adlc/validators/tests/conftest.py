import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os

import pytest


@pytest.fixture(autouse=True)
def _hook_env_does_not_leak():
    """`hook._mark_subagent` sets ADLC_SUBAGENT in the process, as it must for one hook call. In the test process it
    outlived the hook test, so a later test (test_ui's approval) ran as a subagent and was refused (APR-003)."""
    before = os.environ.get("ADLC_SUBAGENT")
    yield
    if before is None:
        os.environ.pop("ADLC_SUBAGENT", None)
    else:
        os.environ["ADLC_SUBAGENT"] = before
