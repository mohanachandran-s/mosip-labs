"""B119: the newest record per repository decides a re-runnable evidence gate; older attempts are superseded."""
import json
import os
from pathlib import Path

from crewline import gates


def _rec(folder, name, when, code, repo="/r"):
    p = folder / name
    p.write_text(json.dumps({"command": "mvn test", "exit_code": code, "started_at": when, "repo": repo}),
                 encoding="utf-8")
    return p


def test_newest_wins_and_older_are_listed(tmp_path):
    old = _rec(tmp_path, "unit.json", "2026-12-04T10:00:00Z", 1)
    mid = _rec(tmp_path, "step6-unit-clean.json", "2026-12-04T12:00:00Z", 0)
    new = _rec(tmp_path, "unit-final.json", "2026-12-04T15:07:59Z", 0)
    keep, superseded = gates._newest_per_repo([old, mid, new])
    assert keep == [new] and {o for o, _ in superseded} == {old, mid}


def test_a_newer_failure_is_what_counts(tmp_path):
    good = _rec(tmp_path, "unit.json", "2026-12-04T10:00:00Z", 0)
    bad = _rec(tmp_path, "unit-2.json", "2026-12-04T11:00:00Z", 1)
    assert gates._newest_per_repo([good, bad])[0] == [bad]


def test_each_repository_keeps_its_own_newest(tmp_path):
    a = _rec(tmp_path, "unit-a.json", "2026-12-04T10:00:00Z", 0, repo="/a")
    b = _rec(tmp_path, "unit-b.json", "2026-12-04T09:00:00Z", 0, repo="/b")
    assert set(gates._newest_per_repo([a, b])[0]) == {a, b}
