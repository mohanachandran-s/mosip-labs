"""I119: a copy warns when a newer ADLC Framework has run elsewhere on this machine. HOTLIST-INTO-ADMIN ran the 0.10.0
plugin for a day while the 0.13 checkout sat beside it, and VER-005 only compared plugin-cache siblings."""
from __future__ import annotations

import json
from pathlib import Path

from adlc import version


def _copy(root: Path, ver: str) -> Path:
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": ver}), encoding="utf-8")
    return root


def test_an_older_plugin_copy_names_a_newer_checkout_that_ran_here(tmp_path):
    checkout = _copy(tmp_path / "work" / "adlc-1.4", "1.4.0")
    cached = _copy(tmp_path / "plugins" / "cache" / "mosip-labs" / "adlc" / "1.3.0", "1.3.0")
    assert version.stale_install(cached) == ""
    version.register(checkout)
    msg = version.stale_install(cached)
    assert msg.startswith("VER-005") and "1.4.0" in msg and (checkout / "bin" / "adlc").as_posix() in msg
    assert version.stale_install(checkout) == ""               # the newer copy does not warn


def test_a_checkout_names_a_newer_copy_and_the_version_is_read_now(tmp_path):
    old = _copy(tmp_path / "a", "1.2.0")
    new = _copy(tmp_path / "b", "1.3.0")
    version.register(old)
    version.register(new)
    assert "1.3.0" in version.stale_install(old)
    (new / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "1.1.0"}), encoding="utf-8")
    assert version.stale_install(old) == ""                    # recorded 1.3.0, but it is 1.1.0 now


def test_a_copy_that_is_gone_is_dropped(tmp_path):
    gone = _copy(tmp_path / "gone", "9.0.0")
    here = _copy(tmp_path / "here", "1.0.0")
    version.register(gone)
    (gone / ".claude-plugin" / "plugin.json").unlink()
    assert version.stale_install(here) == ""
    version.register(here)
    rows = json.loads(version._copies().read_text(encoding="utf-8"))
    assert list(rows) == [here.resolve().as_posix()]


def test_a_broken_list_is_ignored(tmp_path):
    version._copies().parent.mkdir(parents=True, exist_ok=True)
    version._copies().write_text("{not json", encoding="utf-8")
    here = _copy(tmp_path / "here", "1.0.0")
    assert version.stale_install(here) == ""
    version.register(here)
    assert json.loads(version._copies().read_text(encoding="utf-8")) == {here.resolve().as_posix(): "1.0.0"}
