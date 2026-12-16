"""I131: a guard fix inside one version reaches a running session.

SYNCDATA-INTO-ADMIN: B192 made the guard refuse `git rm -f`; it was fixed in the same 1.4.0, but the session kept briefing
its agents to stop for `git rm -f`, and the task sat idle two hours on a manual step nobody needed.
"""
import shutil
from pathlib import Path

from adlc import version
from adlc.workspace import CORE


def _core_copy(tmp_path):
    core = tmp_path / "core"
    (core / "validators" / "adlc").mkdir(parents=True)
    for name in version.RULE_FILES:
        shutil.copy(CORE / "validators" / "adlc" / name, core / "validators" / "adlc" / name)
    return core


def test_a_rules_change_is_said_once_per_session(tmp_path):
    core = _core_copy(tmp_path)
    assert version.rules_changed("s1", core) is False          # session start records the rules, says nothing
    assert version.rules_changed("s1", core) is False          # unchanged
    guard = core / "validators" / "adlc" / "guard.py"
    guard.write_text(guard.read_text(encoding="utf-8") + "\n# fix\n", encoding="utf-8")
    assert version.rules_changed("s1", core) is True           # the fix lands mid-session: said once
    assert version.rules_changed("s1", core) is False
    assert version.rules_changed("s2", core) is False          # a session that starts after the fix has nothing to re-check
    assert "adlc guard --shell" in version.RULES_CHANGED


def test_an_odd_session_id_is_ignored(tmp_path):
    core = _core_copy(tmp_path)
    assert version.rules_changed("", core) is False
    assert version.rules_changed("../../x", core) is False
    assert not list(Path(version._home()).glob("**/x.rules"))


def test_the_post_hook_carries_the_notice(tmp_path, monkeypatch):
    from adlc import hook
    calls = iter([True, False])
    monkeypatch.setattr(version, "rules_changed", lambda sid, core=CORE: next(calls))

    class Clean:
        findings, status = [], "PASS"
    monkeypatch.setattr("adlc.guard.post_shell", lambda m, cwd: Clean())
    monkeypatch.setattr(hook, "find_active_manifest", lambda cwd=None: tmp_path / "task-manifest.json")
    first = hook.handle("post", {"session_id": "s1"}, cwd=str(tmp_path))
    assert first == {"additional_context": version.RULES_CHANGED}
    assert hook.handle("post", {"session_id": "s1"}, cwd=str(tmp_path)) == {"permission": "allow"}
