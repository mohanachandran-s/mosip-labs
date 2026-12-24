"""I178: VER-005 is said once, and a copy under the temp folder is not a copy a task runs on."""
from __future__ import annotations

import json
from pathlib import Path

from adlc import version


def _copy(root: Path, ver: str) -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": ver}), encoding="utf-8")
    return root


def test_the_same_line_is_said_once_then_again_when_it_changes(monkeypatch):
    assert version.say_once("VER-005 a") is True
    assert version.say_once("VER-005 a") is False
    assert version.say_once("VER-005 b") is True
    monkeypatch.setattr(version, "NOTICE_EVERY", 0)
    assert version.say_once("VER-005 a") is True                    # said again once the window is over


def test_a_copy_under_the_temp_folder_is_not_recorded_or_counted(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_TEMP_COPIES", raising=False)
    mine = _copy(tmp_path / "mine", "1.7.0")
    scratch = _copy(tmp_path / "scratch", "1.8.0")                # tmp_path is under the temp folder
    version.register(scratch)
    assert scratch.resolve().as_posix() not in version._read_copies()
    (version._copies()).write_text(json.dumps({scratch.resolve().as_posix(): "1.8.0"}), encoding="utf-8")
    assert version._newer_elsewhere(mine.resolve()) is None          # an old record of it is ignored too
    monkeypatch.setenv("ADLC_TEMP_COPIES", "1")
    assert version._newer_elsewhere(mine.resolve()) is not None      # the real problem still warns


def test_a_review_round_reviews_its_own_diff(tmp_path):                                      # I180
    import subprocess
    from adlc.review_round import review_base, review_scope
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    (r / "a.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(r), "add", "."], check=True)
    subprocess.run(["git", "-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x"], check=True)
    sha = subprocess.run(["git", "-C", str(r), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    doc = {"task_type": "review-round", "scope": {"repositories": [{"path": str(r)}]},
           "review_round": {"comments": [{"id": "C1", "decision": "agreed", "fix": "remove the default"}]}}
    assert review_base(doc, str(r)) == sha
    doc["review_round"]["base_commit"] = "abc123"
    assert review_base(doc, str(r)) == "abc123"
    assert review_base({"task_type": "feature", "scope": {}}, str(r)) == ""             # other tasks unchanged
    text = "\n".join(review_scope(doc))
    assert "C1: remove the default" in text and "clause" in text
