"""I112: `adlc wait` waits on a log in Python; GRD-023 refuses the leaking `tail -f /dev/null` sleep."""
import pytest

from adlc.guard import classify_shell
from adlc.waitfile import wait


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_until_matches_a_line_written_later(tmp_path):
    log = tmp_path / "mvn.log"
    log.write_text("[INFO] building\n", encoding="utf-8")
    clock = Clock()

    def sleep(s):
        clock.sleep(s)
        if clock.t >= 6:
            log.write_text("[INFO] building\n[INFO] BUILD SUCCESS\n", encoding="utf-8")
    res = wait(str(log), r"BUILD (SUCCESS|FAILURE)", timeout=60, clock=clock, sleep=sleep)
    assert res.status == "PASS" and "BUILD SUCCESS" in res.findings[0].message


def test_timeout_blocks(tmp_path):
    log = tmp_path / "mvn.log"
    log.write_text("[INFO] building\n", encoding="utf-8")
    clock = Clock()
    res = wait(str(log), "BUILD SUCCESS", timeout=10, clock=clock, sleep=clock.sleep)
    assert res.status == "FAIL" and res.findings[0].rule_id == "WAT-002"


def test_quiet_returns_when_the_file_stops_changing(tmp_path):
    log = tmp_path / "rig.log"
    log.write_text("done\n", encoding="utf-8")
    clock = Clock()
    res = wait(str(log), quiet=30, timeout=600, clock=clock, sleep=clock.sleep)
    assert res.status == "PASS" and "unchanged for 30s" in res.findings[0].message


def test_nothing_to_wait_for_or_a_bad_regex(tmp_path):
    assert wait(str(tmp_path / "x"), timeout=1).status == "FAIL"
    assert wait(str(tmp_path / "x"), "(", timeout=1).status == "FAIL"


@pytest.mark.parametrize("cmd", [
    "read -t 5 < <(tail -f /dev/null)",
    "tail -f /dev/null & sleep 1",
    "tail --follow /dev/null",
])
def test_tail_follow_dev_null_is_refused(cmd):
    assert classify_shell(cmd) == "deny_tail_null"


@pytest.mark.parametrize("cmd", ["tail -n 50 build.log", "tail -f build.log", "git log -1 > /dev/null"])
def test_other_tails_are_not(cmd):
    assert classify_shell(cmd) != "deny_tail_null"
