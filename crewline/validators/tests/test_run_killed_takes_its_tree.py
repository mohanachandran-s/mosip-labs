"""I83: Claude Code reaped a background `crewline run` on low memory; mvn and its surefire fork (3.8 GB) kept running.
The run's job object is kill-on-close, so killing crewline takes the tree with it."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(os.name != "nt", reason="Windows job objects")
def test_killing_crewline_run_kills_the_grandchild(tmp_path):
    pidf = tmp_path / "gc.pid"
    child = (f"import subprocess,sys; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
             f"open(r'{pidf}','w').write(str(p.pid)); p.wait()")
    run = subprocess.Popen([sys.executable, "-m", "crewline", "run", "--repo", str(ROOT), "--out", str(tmp_path / "r.json"),
                            "--", sys.executable, "-c", child], cwd=str(ROOT / "validators"))
    gc = 0
    for _ in range(60):
        time.sleep(0.5)
        if pidf.is_file() and pidf.read_text().strip():
            gc = int(pidf.read_text())
            break
    assert gc, "the grandchild did not start"
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(run.pid)], capture_output=True)   # crewline only, not /T
        time.sleep(2)
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {gc}"], capture_output=True, text=True).stdout
        assert str(gc) not in listed
    finally:
        subprocess.run(["taskkill", "/F", "/PID", str(gc)], capture_output=True)


def test_a_normal_exit_leaves_what_the_command_started(tmp_path):
    """close() clears kill-on-close, so a stack started on purpose outlives the run (B129)."""
    from crewline import evidence
    code, why = evidence._watch([sys.executable, "-c", "print('ok')"], str(tmp_path), dict(os.environ),
                                tmp_path / "x.log", None, None)
    assert code == 0 and why == ""
