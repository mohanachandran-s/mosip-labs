"""B109: EVD-013 refused a third run although the jar had been rebuilt since the two failures.

The failures ran on a stale jar; a rebuild and a stack restart succeeded afterwards; the digest could not see the change
(the jar is git-ignored). A different command that succeeded after the failures now starts the count again. An identical
retry with nothing in between is still refused, and records written without a .json suffix are counted too.
"""
import json

from crewline import evidence

SIG = "bash ./run-local.sh test smoke"


def _rec(folder, name, command, code, when):
    (folder / name).write_text(json.dumps({"command": command, "exit_code": code, "started_at": when}), encoding="utf-8")


def test_two_failures_with_nothing_between_still_block(tmp_path):
    _rec(tmp_path, "a.json", SIG, 1, "2026-12-04T08:40:16Z")
    _rec(tmp_path, "b.json", SIG, 1, "2026-12-04T08:44:02Z")
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split()) == 2


def test_a_rebuild_that_succeeded_after_the_failures_resets_the_count(tmp_path):
    _rec(tmp_path, "a.json", SIG, 1, "2026-12-04T08:40:16Z")
    _rec(tmp_path, "b.json", SIG, 1, "2026-12-04T08:44:02Z")
    _rec(tmp_path, "build", "mvn -B install -pl svc", 0, "2026-12-04T09:03:11Z")     # no .json suffix
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split()) == 0


def test_a_success_before_the_failures_does_not_reset(tmp_path):
    _rec(tmp_path, "build", "mvn -B install -pl svc", 0, "2026-12-04T08:30:00Z")
    _rec(tmp_path, "a.json", SIG, 1, "2026-12-04T08:40:16Z")
    _rec(tmp_path, "b", SIG, 1, "2026-12-04T08:44:02Z")                               # no .json suffix: counted
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split()) == 2


def test_a_failed_rebuild_does_not_reset(tmp_path):
    _rec(tmp_path, "a.json", SIG, 1, "2026-12-04T08:40:16Z")
    _rec(tmp_path, "b.json", SIG, 1, "2026-12-04T08:44:02Z")
    _rec(tmp_path, "build", "mvn -B install", 1, "2026-12-04T08:55:59Z")
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split()) == 2


def _rec_d(folder, name, command, code, when, digest):
    (folder / name).write_text(json.dumps({"command": command, "exit_code": code, "started_at": when,
                                           "worktree_digest": digest}), encoding="utf-8")


def test_failures_on_other_sources_do_not_count(tmp_path):
    """B117: the YAML was fixed between the failures; the retry runs on new sources."""
    _rec_d(tmp_path, "a.json", SIG, 1, "2026-12-04T14:18:42Z", "d0275d6c")
    _rec_d(tmp_path, "b.json", SIG, 1, "2026-12-04T14:36:19Z", "b00e4401")
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split(), "f00dfeed") == 0
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split(), "b00e4401") == 1


def test_two_failures_on_the_same_sources_still_block(tmp_path):
    _rec_d(tmp_path, "a.json", SIG, 1, "2026-12-04T14:18:42Z", "b00e4401")
    _rec_d(tmp_path, "b.json", SIG, 1, "2026-12-04T14:36:19Z", "b00e4401")
    assert evidence._repeat_failures(str(tmp_path / "c.json"), SIG.split(), "b00e4401") == 2
