"""ADLC Framework's own version: what machines install, and the rule that every shipped change raises it.

  python -m adlc version                          print the version of this ADLC Framework
  python -m adlc version --repo <git root> --base <ref>   (CI on a pull request)

Claude Code updates an installed plugin only when `version` in .claude-plugin/plugin.json changes, so a change that
ships without a bump stays invisible on machines that already have ADLC Framework.

  VER-001  files that ship to users changed since <base> but the version is not higher                     BLOCK
  VER-002  VERSION and .claude-plugin/plugin.json disagree                                                 BLOCK
  VER-003  version is not MAJOR.MINOR.PATCH                                                                BLOCK
  VER-004  the version (and, with --base, the base version and the shipped files that changed)            INFO
  VER-005  this copy runs from the plugin cache but a newer version sits beside it: the session (or a
           full-path call) uses a stale ADLC Framework; restart the session after `/plugin update`                WARN

Every command prints the VER-005 line on stderr, so a session that started before the plugin was installed or
updated (MAT-ONBOARD ran the 0.7.2 CLI by full path with 0.8.0 installed) finds out on its first call.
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


def stale_install(core: Path = CORE) -> str:
    """'' or a one-line warning when <cache>/<marketplace>/adlc/<ver>/ has a higher sibling version."""
    core = core.resolve()
    if "cache" not in core.parts or not _key(core.name):
        return ""
    mine = _key(current(core)) or _key(core.name)
    newer = [d for d in core.parent.iterdir() if d.is_dir() and _key(d.name) and _key(d.name) > mine
             and (d / PLUGIN).is_file()]
    if not newer:
        return ""
    best = max(newer, key=lambda d: _key(d.name))
    return (f"VER-005 running ADLC Framework {core.name} from the plugin cache, but {best.name} is installed beside it: "
            f"restart the session so it loads {best.name} (do not call an older copy by full path)")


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
