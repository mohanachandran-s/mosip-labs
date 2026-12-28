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


@pytest.fixture(autouse=True)
def _adlc_home(tmp_path_factory, monkeypatch):
    """I119: every CLI call records its copy in <ADLC_HOME>/copies.json; tests keep that out of the real home."""
    monkeypatch.setenv("ADLC_HOME", str(tmp_path_factory.mktemp("adlc-home")))
    monkeypatch.setenv("ADLC_LEARN_HELPER", "off")  # no test starts a real Claude Code (tutor.py)
    monkeypatch.setenv("ADLC_TEMP_COPIES", "1")     # I178: copies under the temp folder count in tests
