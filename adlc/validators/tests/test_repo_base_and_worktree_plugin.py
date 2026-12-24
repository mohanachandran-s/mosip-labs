"""B236: a dependency repository's own base; B237: a worktree gets the module's local plugin settings."""
import json
import subprocess
from pathlib import Path

from adlc import gates, records, task
from test_sdlc import doc, write  # noqa: F401


def _git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True).stdout.strip()


def _init(p: Path) -> str:
    p.mkdir(parents=True)
    _git(p, "init", "-q"); _git(p, "config", "user.email", "t@t"); _git(p, "config", "user.name", "t")
    (p / "f.txt").write_text("x\n", encoding="utf-8")
    _git(p, "add", "-A"); _git(p, "commit", "-qm", "c")
    return _git(p, "rev-parse", "HEAD")


def test_paths_base_sets_one_repository_and_the_shared_base_does_not_override_it(tmp_path):
    a_sha, b_sha = _init(tmp_path / "admin"), _init(tmp_path / "config")
    scope = {"module": "svc", "base_commit": a_sha, "repositories": [
        {"name": "admin", "path": (tmp_path / "admin").as_posix(), "role": "primary"},
        {"name": "config", "path": (tmp_path / "config").as_posix(), "role": "dependency"}]}
    m = Path(write(tmp_path, doc(scope=scope)))
    assert records.scope_set(str(m), [], "nope", "config").status != "PASS"          # not a commit there: refused
    assert records.scope_set(str(m), [], "HEAD", "missing").status != "PASS"
    assert records.scope_set(str(m), [], "HEAD", "config").status == "PASS"
    saved = json.loads(m.read_text(encoding="utf-8"))
    cfg = saved["scope"]["repositories"][1]
    assert cfg["baseline_commit"] == b_sha
    assert gates.Repo(str(m), saved, cfg).base == b_sha                               # not admin's commit
    assert gates.Repo(str(m), saved, saved["scope"]["repositories"][0]).base == a_sha


def test_a_worktree_gets_the_modules_local_plugin_settings_and_status_warns_without_them(tmp_path, monkeypatch):
    clone = tmp_path / "mod"; _init(clone)
    (clone / ".claude").mkdir()
    (clone / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"adlc@mosip-labs": True}}))
    (clone / ".claude" / "settings.local.json").write_text(json.dumps(
        {"enabledPlugins": {"adlc@adlc-local": True, "adlc@mosip-labs": False}}))
    tree = clone / "wt"
    _git(clone, "worktree", "add", "-q", str(tree), "-b", "w")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    assert "no ADLC plugin" in task.plugin_off(tree)                                  # the real problem is reported
    task._enable_plugin(tree, None, clone)
    got = json.loads((tree / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["enabledPlugins"]
    assert got == {"adlc@mosip-labs": False, "adlc@adlc-local": True}
    assert task.plugin_off(tree) == ""
    assert task.plugin_off(clone) == ""                                                # the main checkout: no warning
