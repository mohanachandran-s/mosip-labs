"""B236: a dependency repository's own base; B237: a worktree gets the module's local plugin settings."""
import json
import subprocess
from pathlib import Path

from adlc import gates, records, task
from test_sdlc import doc, write  # noqa: F401

import sys
OK = [sys.executable, "-c", "print('Tests run: 1, Failures: 0, Errors: 0, Skipped: 0')"]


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


def test_smoke_and_system_records_ignore_unit_test_changes(tmp_path):
    """B234: a unit test edit after the rigs kept nothing the deployed stack runs from being the same."""
    import sys
    from adlc import evidence
    r = tmp_path / "r"; _init(r)
    (r / "src/test/java").mkdir(parents=True); (r / "src/main/java").mkdir(parents=True)
    (r / "src/test/java/T.java").write_text("class T {}\n"); (r / "src/main/java/A.java").write_text("class A {}\n")
    _git(r, "add", "-A"); _git(r, "commit", "-qm", "code")
    outs = {}
    for kind in ("smoke", "unit"):
        outs[kind] = tmp_path / "ev" / f"{kind}.json"
        assert evidence.capture(str(r), str(outs[kind]), OK, kind=kind).status == "PASS"
    (r / "src/test/java/T.java").write_text("class T { int x; }\n")
    assert not any(f.rule_id == "EVD-002" for f in evidence.run(str(outs["smoke"]), str(r)).findings)
    assert any(f.rule_id == "EVD-002" for f in evidence.run(str(outs["unit"]), str(r)).findings)   # unit still stale
    (r / "src/main/java/A.java").write_text("class A { int y; }\n")
    assert any(f.rule_id == "EVD-002" for f in evidence.run(str(outs["smoke"]), str(r)).findings)  # main code: stale


def test_a_run_that_did_not_start_says_the_record_is_the_old_one(tmp_path):
    """I193: a refused start left the old record and log in place, and a script reported them as new."""
    import sys
    from adlc import evidence
    r = tmp_path / "r"; _init(r)
    out = tmp_path / "ev" / "smoke.json"
    assert evidence.capture(str(r), str(out), OK, kind="smoke").status == "PASS"
    old = json.loads(out.read_text(encoding="utf-8"))["started_at"]
    res = evidence.capture(str(r), str(out), OK, cwd=str(tmp_path / "missing"), kind="smoke")
    assert res.status != "PASS"
    assert res.summary.startswith("NOT STARTED") and old in res.summary, res.to_text()
    ok = evidence.capture(str(r), str(out), OK, kind="smoke")
    assert "NOT STARTED" not in ok.to_text()                                           # a real run: no note
