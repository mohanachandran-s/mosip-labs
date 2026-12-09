"""B172: the isolated task Maven cache reads ~/.m2 through Maven's read-only tail."""
from pathlib import Path

from adlc import evidence


def test_install_reads_shared_cache_but_writes_task_cache(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".m2" / "repository").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    cmd, note = evidence._isolate_maven(["mvn", "-B", "install"], str(tmp_path / "t" / "evidence" / "b.json"))
    assert cmd[1] == f"-Dmaven.repo.local={tmp_path / 't' / 'm2'}"
    assert cmd[2] == f"-Dmaven.repo.local.tail={home / '.m2' / 'repository'}"
    assert cmd[3:] == ["-B", "install"] and "reading" in note


def test_no_shared_cache_or_own_tail_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "nohome")
    cmd, _ = evidence._isolate_maven(["mvn", "install"], str(tmp_path / "evidence" / "b.json"))
    assert not any(c.startswith("-Dmaven.repo.local.tail") for c in cmd)
    (tmp_path / "h" / ".m2" / "repository").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "h")
    own = ["mvn", "-Dmaven.repo.local.tail=D:/other", "install"]
    cmd, _ = evidence._isolate_maven(own, str(tmp_path / "evidence" / "b.json"))
    assert sum(c.startswith("-Dmaven.repo.local.tail") for c in cmd) == 1


def test_explicit_repo_local_is_untouched(tmp_path):
    cmd = ["mvn", "-Dmaven.repo.local=D:/m2", "install"]
    assert evidence._isolate_maven(cmd, str(tmp_path / "evidence" / "b.json")) == (cmd, "")
