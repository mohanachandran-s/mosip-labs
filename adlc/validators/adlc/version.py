"""ADLC Framework's own version: what machines install, and the rule that every shipped change raises it.

  python -m adlc version                          print the version of this ADLC Framework
  python -m adlc version --repo <git root> --base <ref>   (CI on a pull request)

Claude Code updates an installed plugin only when `version` in .claude-plugin/plugin.json changes, so a change that
ships without a bump stays invisible on machines that already have ADLC Framework.

  VER-001  files that ship to users changed since <base> but the version is not higher                     BLOCK
  VER-002  VERSION and .claude-plugin/plugin.json disagree                                                 BLOCK
  VER-003  version is not MAJOR.MINOR.PATCH                                                                BLOCK
  VER-004  the version (and, with --base, the base version and the shipped files that changed)            INFO
  VER-005  a newer ADLC Framework is on this machine: beside this copy in the plugin cache (restart the session
           after `/plugin update`), or another copy that has run here, such as a checkout called by full path   WARN

Every command prints the VER-005 line on stderr (once per 12 hours for the same line, I178), so a session that started before the plugin was installed or
updated (MAT-ONBOARD ran the 0.7.2 CLI by full path with 0.8.0 installed) finds out on its first call.

I119: the cache check alone could not see a copy outside the cache. HOTLIST-INTO-ADMIN ran the 0.10.0 plugin for a day
while the 0.13 checkout the PMS task used sat on the same machine, and nothing said so. Every copy that runs now records
its root and version in <ADLC_HOME or ~/.adlc>/copies.json, and a copy warns when a recorded copy that still exists is
newer. A copy that is gone is dropped from the list.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .gitio import git
from .result import BLOCK, INFO, WARN, Result

CORE = Path(__file__).resolve().parents[2]
PLUGIN = Path(".claude-plugin/plugin.json")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
NOT_SHIPPED = ("validators/tests/", "evals/", "ci/")     # checked in CI, but nothing a user's session loads


def current(core: Path = CORE) -> str:
    try:
        return str(json.loads((core / PLUGIN).read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError):
        return ""


def _key(v: str) -> tuple[int, ...] | None:
    m = SEMVER.match(v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def started_before(doc: dict, version: str) -> bool:
    """The task records an ADLC version lower than `version`. False when it records none."""
    began, limit = _key(str(doc.get("adlc_version") or "")), _key(version)
    return began is not None and limit is not None and began < limit


def started_on(doc: dict, version: str) -> bool:
    """The task records `version` or a later one. False when it records none."""
    began, limit = _key(str(doc.get("adlc_version") or "")), _key(version)
    return began is not None and limit is not None and began >= limit


def _home() -> Path:
    import os
    return Path(os.environ.get("ADLC_HOME") or (Path.home() / ".adlc"))


def _copies() -> Path:
    return _home() / "copies.json"


def _read_copies() -> dict[str, str]:
    try:
        rows = json.loads(_copies().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in rows.items()} if isinstance(rows, dict) else {}


def _scratch(root: Path) -> bool:
    """I178: a copy under the temp folder is a build or test worktree, not one a task runs on. REVIEW-ROUND-2 was told
    '1.8.0 has run on this machine from .../Temp/.../scratchpad/adlc-rebase' after a fix was tested there."""
    import os
    import tempfile
    if os.environ.get("ADLC_TEMP_COPIES") == "1":     # the validator tests build their copies under the temp folder
        return False
    try:
        tmp = Path(tempfile.gettempdir()).resolve()
        root = root.resolve()
    except OSError:
        return False
    return root == tmp or tmp in root.parents


def register(core: Path = CORE) -> None:
    """Record this copy's root and version for VER-005 (I119). Copies that are gone are dropped. Never raises."""
    try:
        core = core.resolve()
        ver = current(core)
        if not _key(ver) or _scratch(core):
            return
        rows = {k: v for k, v in _read_copies().items() if (Path(k) / PLUGIN).is_file()}
        key = core.as_posix()
        if rows.get(key) == ver:
            return
        rows[key] = ver
        _copies().parent.mkdir(parents=True, exist_ok=True)
        tmp = _copies().with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(_copies())
    except OSError:
        return


def _newer_elsewhere(core: Path) -> tuple[str, Path] | None:
    """The newest recorded copy, other than this one, whose version (read now, not as recorded) is above this copy's."""
    mine = _key(current(core))
    if not mine:
        return None
    best: tuple[tuple[int, ...], str, Path] | None = None
    for root in _read_copies():
        other = Path(root)
        try:
            if other.resolve() == core or _scratch(other):
                continue
        except OSError:
            continue
        ver = current(other)
        k = _key(ver)
        if k and k > mine and (best is None or k > best[0]):
            best = (k, ver, other)
    return (best[1], best[2]) if best else None


def _cli(root: Path) -> str:
    return (root / "bin" / "adlc").as_posix()


RULE_FILES = ("guard.py", "change_scope.py", "test_integrity.py")


def rules_digest(core: Path = CORE) -> str:
    """I131: a fingerprint of the code that refuses things (guard, change-scope, test freeze). A fix inside one version
    gave a running session no signal, so SYNCDATA-INTO-ADMIN kept a workaround learned from a false refusal (B192):
    its briefs told agents to stop for `git rm -f`, and the task sat idle two hours on a manual step."""
    import hashlib
    h = hashlib.sha256()
    for name in RULE_FILES:
        try:
            h.update((core / "validators" / "adlc" / name).read_bytes())
        except OSError:
            continue
    return h.hexdigest()[:16]


def rules_changed(session_id: str, core: Path = CORE) -> bool:
    """Record this session's view of the rules; True once when they changed since the session last looked."""
    if not session_id or not re.fullmatch(r"[\w.-]{1,128}", session_id):
        return False
    path = _home() / "sessions" / f"{session_id}.rules"
    now = rules_digest(core)
    try:
        before = path.read_text(encoding="utf-8").strip()
    except OSError:
        before = ""
    if before == now:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(now + "\n", encoding="utf-8")
    except OSError:
        return False
    return bool(before)


RULES_CHANGED = ("ADLC Framework guard rules changed since this session started (same version, a fix). A refusal seen "
                 "earlier may no longer apply: before telling a subagent to stop or giving the person a command to run, "
                 "check it with `adlc guard --shell \"<command>\"` and run it yourself when it passes.")


def stale_install(core: Path = CORE) -> str:
    """'' or a one-line warning: <cache>/<marketplace>/adlc/<ver>/ has a higher sibling version, or another copy that
    ran on this machine is newer (I119)."""
    core = core.resolve()
    if "cache" not in core.parts or not _key(core.name):
        other = _newer_elsewhere(core)
        if other is None:
            return ""
        ver, root = other
        return (f"VER-005 running ADLC Framework {current(core)} from {core.as_posix()}, but {ver} has run on this "
                f"machine from {root.as_posix()}: if this task should use it, call {_cli(root)} (or install it and "
                "restart the session); tell the person which copy the task runs on")
    mine = _key(current(core)) or _key(core.name)
    newer = [d for d in core.parent.iterdir() if d.is_dir() and _key(d.name) and _key(d.name) > mine
             and (d / PLUGIN).is_file()]
    if newer:
        best = max(newer, key=lambda d: _key(d.name))
        return (f"VER-005 running ADLC Framework {core.name} from the plugin cache, but {best.name} is installed beside "
                f"it: restart the session so it loads {best.name} (do not call an older copy by full path)")
    other = _newer_elsewhere(core)
    if other is None:
        return ""
    ver, root = other
    return (f"VER-005 running ADLC Framework {core.name} from the plugin cache, but {ver} has run on this machine from "
            f"{root.as_posix()}: if this task should use it, call {_cli(root)} (or install it and restart the "
            "session); tell the person which copy the task runs on")


NOTICE_EVERY = 12 * 3600


def say_once(text: str) -> bool:
    """I178: the same VER-005 line was printed on every `adlc` call of a task (service start, gateway, each rig build,
    coverage), though the person had chosen the copy and the session could not act on it. A line is said once, then
    again only after NOTICE_EVERY seconds or when its text changes (another copy, another version)."""
    import hashlib
    import time
    if not text:
        return False
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    path = _home() / "notices.json"
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}
    now = time.time()
    if now - float(seen.get(key) or 0) < NOTICE_EVERY:
        return False
    seen = {k: v for k, v in seen.items() if now - float(v or 0) < NOTICE_EVERY}
    seen[key] = now
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(seen) + "\n", encoding="utf-8")
    except OSError:
        pass
    return True


def acknowledge(manifest_path: str, ver: str | None = None, core: Path = CORE) -> Result:
    """Record that CHANGELOG.md was read for the running version, so MAN-016 does not repeat."""
    ver = ver or current(core)
    res = Result("version", inputs={"version": ver, "manifest": manifest_path})
    if not _key(ver):
        res.add("VER-003", BLOCK, f"--ack {ver!r} is not MAJOR.MINOR.PATCH")
        return res.finish()
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        res.add("VER-006", BLOCK, f"cannot read {manifest_path}: {e}")
        return res.finish()
    if not isinstance(doc, dict):
        res.add("VER-006", BLOCK, "manifest is not an object")
        return res.finish()
    doc["version_ack"] = ver
    import jsonschema
    from . import manifest
    schema = json.loads(manifest.SCHEMA.read_text(encoding="utf-8"))
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(doc))
    if errors:
        res.add("VER-006", BLOCK, errors[0].message)
        return res.finish()
    Path(manifest_path).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest.stamp_manifest(manifest_path)
    res.add("VER-006", INFO, f"acknowledged ADLC Framework {ver} on {manifest_path}")
    return res.finish()


def _where(core: Path) -> str:
    """Dev checkout or plugin cache, plus branch, commit and whether the tree is dirty."""
    kind = "plugin cache" if "cache" in core.parts and _key(core.name) else "dev checkout"
    try:
        branch = git(str(core), "rev-parse", "--abbrev-ref", "HEAD").strip()
        commit = git(str(core), "rev-parse", "--short", "HEAD").strip()
        dirty = " dirty" if git(str(core), "status", "--porcelain").strip() else ""
        loc = f"{branch}@{commit}{dirty}"
    except (RuntimeError, OSError):
        loc = "not a git checkout"
    return f"from {kind} at {core} ({loc})"


def doctor(core: Path = CORE) -> Result:
    """Which ADLC Framework this process loaded, and whether PATH points at the same tree."""
    import shutil
    res = run(core=core)
    which = shutil.which("adlc") or shutil.which("adlc.cmd") or ""
    res.add("VER-007", INFO, f"PATH adlc: {which or 'not on PATH'}")
    if which:
        try:
            target = Path(which).resolve()
        except OSError:
            target = Path(which)
        if core.resolve() not in target.parents and target != core.resolve():
            res.add("VER-007", WARN, f"PATH points at {target}, this process loaded {core.resolve()}")
    return res.finish()


def run(repo: str | None = None, base: str | None = None, core: Path = CORE) -> Result:
    v = current(core)
    res = Result("version", inputs={"version": v, "base": base or ""})
    stale = stale_install(core)
    if stale:
        res.add("VER-005", WARN, stale[len("VER-005 "):])
    if not _key(v):
        res.add("VER-003", BLOCK, f"plugin.json version {v!r} is not MAJOR.MINOR.PATCH", path=str(PLUGIN))
    vf = core / "VERSION"
    if vf.is_file() and vf.read_text(encoding="utf-8").strip() != v:
        res.add("VER-002", BLOCK, f"VERSION says {vf.read_text(encoding='utf-8').strip()!r} but plugin.json says {v!r}",
                path="VERSION", remediation="keep both at the same version")
    if not base:
        place = _where(core)
        res.add("VER-004", INFO, f"ADLC Framework {v} {place}")
        return res.finish()
    top = Path(git(repo or str(core), "rev-parse", "--show-toplevel").strip())
    prefix = core.resolve().relative_to(top.resolve()).as_posix()
    prefix = "" if prefix == "." else prefix + "/"
    changed = [p[len(prefix):] for p in git(str(top), "diff", "--name-only", f"{base}...HEAD", "--", prefix or ".").splitlines()
               if p.startswith(prefix)]
    shipped = [p for p in changed if not p.startswith(NOT_SHIPPED)]
    try:
        old = str(json.loads(git(str(top), "show", f"{base}:{prefix}{PLUGIN.as_posix()}")).get("version", ""))
    except (RuntimeError, ValueError):
        old = ""                                                  # no plugin at the base: first release
    res.inputs.update(base_version=old, shipped_changed=len(shipped))
    res.add("VER-004", INFO, f"ADLC Framework {old or '(none)'} at {base} -> {v}; {len(shipped)} shipped file(s) changed",
            evidence=", ".join(shipped[:10]))
    if shipped and old and _key(v) and _key(old) and _key(v) <= _key(old):
        res.add("VER-001", BLOCK, f"{len(shipped)} shipped file(s) changed but the version is still {v} (base {old}): "
                                  "machines that have ADLC Framework would never receive this change",
                path=str(PLUGIN), evidence=", ".join(shipped[:10]),
                remediation="raise .claude-plugin/plugin.json and VERSION (patch: fix, minor: new rule/gate/agent, "
                            "major: a change that breaks tasks in progress) and add a CHANGELOG.md entry")
    return res.finish()
