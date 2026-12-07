"""B129: a `crewline run` stop (stall / timeout / --fail-on) takes every process the run started, including one a
Git Bash subshell left behind (no Windows parent link); a service the command starts on purpose survives a normal exit."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

import pytest

from crewline import evidence

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(not BASH, reason="needs bash")


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:                                                    # a zombie is gone for our purpose
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return fh.read().split()[2] != "Z"
    except OSError:
        return True


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def _child(pidfile) -> str:
    py = sys.executable.replace("\\", "/")
    return (f"'{py}' -c \"import os,time;open('{pidfile.as_posix()}','w').write(str(os.getpid()));"
            f"time.sleep(120)\"")


def _pid(path) -> int:
    for _ in range(40):
        if path.exists() and path.read_text().strip():
            return int(path.read_text())
        time.sleep(0.25)
    raise AssertionError(f"{path} not written")


def test_a_stop_kills_the_orphaned_grandchild(tmp_path):
    pidf = tmp_path / "a.pid"
    argv = [BASH, "-c", f"({_child(pidf)} &) ; sleep 2; echo STOPNOW; sleep 60"]
    _, why = evidence._watch(argv, str(tmp_path), dict(os.environ), tmp_path / "a.log", 1, "STOPNOW", None, 0.5)
    pid = _pid(pidf)
    try:
        assert "STOPNOW" in why
        time.sleep(1)
        assert not _alive(pid), "the subshell's child outlived the stop"
    finally:
        _kill(pid)


def test_a_normal_exit_leaves_a_started_service_running(tmp_path):
    pidf = tmp_path / "b.pid"
    argv = [BASH, "-c", f"({_child(pidf)} &) ; sleep 2; echo done"]
    code, why = evidence._watch(argv, str(tmp_path), dict(os.environ), tmp_path / "b.log", 1, None, None, 0.5)
    pid = _pid(pidf)
    try:
        assert code == 0 and not why
        assert _alive(pid), "run-local.sh start's services must outlive a normal exit"
    finally:
        _kill(pid)
