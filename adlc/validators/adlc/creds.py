"""Put the user's environment values into a worktree's config for a run, and take them out again, without printing them.

  adlc creds merge   --from <values file> --into <props> [--into <props> ...]
  adlc creds merge   --from-tracked <repo file> --key SRC[=DEST] [--key ...] --into <props> [--into ...]
  adlc creds merge   --into <props> [--into ...]          (no source: the person's file for this repository)
  adlc creds merge   --from <values file> --save --into <props> [--into ...]   (I162: keep it as the person's file)
  adlc creds restore --into <props> [--into <props> ...]

`merge` reads `key=value` / `key: value` lines from the values file, sets every key that the target already has and
appends the ones it lacks, marks a tracked target `git update-index --skip-worktree` (so it cannot be committed) and keeps
the original next to it as `<props>.adlc-orig` (also excluded). Its output names keys and counts, never values.
`restore` puts the original back and clears skip-worktree. Never run `merge` on the user's own checkout: use the task's
worktrees.

`--from-tracked` takes values a repository already commits, such as a local stack's dev password in its
docker-compose.yml (`- POSTGRES_PASSWORD=...`, `KEY: value`, quoted or not), so an agent can fill a rig config for the
local stack with no step for the person and without the value entering its context: only the keys named with `--key`
are taken (`SRC=DEST` renames, e.g. `POSTGRES_PASSWORD=postgres-password`), and they are read from the file's committed
content at HEAD, never the working copy: an untracked file is refused (CRD-005), and a local edit (a task changing the
compose file for other reasons, or a secret pasted in) neither blocks nor gets read. With no `--from` and no
`--from-tracked`, the values come from the person's own file for the repository,
`<ADLC_HOME or ~/.adlc>/creds/<repository>.properties`, made once and reused by every task (real environments).

  CRD-001  values file or target missing / unreadable                                   BLOCK
  CRD-002  target is not inside a git checkout (cannot be protected from a commit)       BLOCK
  CRD-003  restore: no `<props>.adlc-orig` to restore from                            BLOCK
  CRD-004  merged: keys updated / added (names only)                                     INFO
  CRD-005  --from-tracked file not tracked by git (no committed content at HEAD)         BLOCK
  CRD-006  --key not found in the --from-tracked file                                    BLOCK
  CRD-007  --save: the values file is now the person's file for this repository (path only)    INFO

I162: ARCH-REVIEW-FIXES asked the person to run `creds merge --from <their file>` once per rig, after every rebuild
that reset target/. `--save` copies the person's values file to `<ADLC_HOME or ~/.adlc>/creds/<repository>.properties`
when they run it, so every later merge, rig and task takes no source and the agent runs it itself.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from .gitio import git
from .result import BLOCK, INFO, Result

LINE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*[=:]\s?(.*?)\s*$")
ORIG = ".adlc-orig"


def parse(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if line.lstrip().startswith(("#", "!")):
            continue
        m = LINE.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


COMPOSE_ITEM = re.compile(r"^\s*-\s+")


def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def parse_tracked(text: str) -> dict[str, str]:
    """`key=value` / `key: value` lines, also as compose list items (`- KEY=value`), quotes removed."""
    out = {}
    for line in text.splitlines():
        line = COMPOSE_ITEM.sub("", line, count=1)
        if line.lstrip().startswith(("#", "!")):
            continue
        m = LINE.match(line)
        if m and m.group(2):
            out.setdefault(m.group(1), _unquote(m.group(2)))
    return out


def adlc_home() -> Path:
    return Path(os.environ.get("ADLC_HOME") or (Path.home() / ".adlc"))


def repo_name(path: Path) -> str | None:
    """The repository's name, the same from every worktree: the folder that holds its common .git."""
    common = git(path if path.is_dir() else path.parent, "rev-parse", "--path-format=absolute", "--git-common-dir",
                 check=False).strip()
    if not common:
        return None
    c = Path(common)
    return (c.parent if c.name == ".git" else c).name.removesuffix(".git")


def person_file(path: Path) -> Path | None:
    name = repo_name(path)
    return adlc_home() / "creds" / f"{name}.properties" if name else None


def _tracked_values(source: str, keys: list[str], res: Result) -> dict[str, str] | None:
    p = Path(source)
    if not p.is_file():
        res.add("CRD-001", BLOCK, f"{source} does not exist")
        return None
    top = _top(p)
    rel = p.resolve().relative_to(top.resolve()).as_posix() if top else None
    if not top or not git(top, "ls-files", "--error-unmatch", rel, check=False).strip():
        res.add("CRD-005", BLOCK, f"{source} is not tracked by git: --from-tracked takes only values the repository "
                "already commits; a real secret goes in the person's file (merge with no source)")
        return None
    committed = git(top, "show", f"HEAD:{rel}", check=False)
    if not committed:
        res.add("CRD-005", BLOCK, f"{source} has no committed content at HEAD: --from-tracked reads only that")
        return None
    found = parse_tracked(committed)   # the committed content, never the working copy (a local edit cannot inject)
    out = {}
    for spec in keys:
        src, _, dest = spec.partition("=")
        src, dest = src.strip(), (dest.strip() or src.strip())
        if src not in found:
            res.add("CRD-006", BLOCK, f"{src} is not set in {source}")
            continue
        out[dest] = found[src]
    return out


def _top(path: Path) -> Path | None:
    out = git(path.parent, "rev-parse", "--show-toplevel", check=False).strip()
    return Path(out) if out else None


def _exclude(top: Path, pattern: str) -> None:
    info = Path(git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "info" / "exclude"
    have = info.read_text(encoding="utf-8").splitlines() if info.is_file() else []
    if pattern not in have:
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text("\n".join(have + [pattern]) + "\n", encoding="utf-8")


def merge(source: str | None, targets: list[str], tracked: str | None = None,
          keys: list[str] | None = None, save: bool = False) -> Result:
    res = Result("creds", inputs={"action": "merge", "targets": targets, "from_tracked": tracked, "keys": keys or []})
    if save and (not source or tracked):
        res.add("CRD-001", BLOCK, "--save keeps a --from values file as the person's file; it needs --from")
        return res.finish()
    values: dict[str, str] = {}
    if tracked:
        if not keys:
            res.add("CRD-006", BLOCK, "--from-tracked needs --key SRC[=DEST] for each value to take")
            return res.finish()
        got = _tracked_values(tracked, keys, res)
        if got is None or any(f.severity == BLOCK for f in res.findings):
            return res.finish()
        values.update(got)
    elif keys:
        res.add("CRD-006", BLOCK, "--key goes with --from-tracked")
        return res.finish()
    if not source and not tracked:
        pf = person_file(Path(targets[0])) if targets else None
        if pf is None or not pf.is_file():
            where = pf or "<ADLC_HOME or ~/.adlc>/creds/<repository>.properties"
            res.add("CRD-001", BLOCK, f"no values file: the person makes {where} once (key=value lines, outside every "
                    "repository) and every task reuses it; or pass --from, or --from-tracked for values the "
                    "repository commits",
                    remediation="the person runs, once, with every config this run needs: adlc creds merge --from "
                                "<their values file> --save " + " ".join(f"--into {t}" for t in targets))
            return res.finish()
        source = str(pf)
    if source:
        try:
            text = Path(source).read_text(encoding="utf-8", errors="replace")
            values.update(parse(text))
        except OSError as e:
            res.add("CRD-001", BLOCK, f"cannot read the values file: {e.strerror}")
            return res.finish()
        pf = person_file(Path(targets[0])) if save and targets else None
        if save and pf is None:
            res.add("CRD-002", BLOCK, f"{targets[0] if targets else '--into'} is not in a git checkout: no repository "
                                      "to keep the values file for")
            return res.finish()
        if pf is not None and Path(source).resolve() != pf.resolve():
            pf.parent.mkdir(parents=True, exist_ok=True)
            pf.write_text(text, encoding="utf-8")
            try:
                os.chmod(pf, 0o600)
            except OSError:
                pass
            res.add("CRD-007", INFO, f"saved as {pf}: later merges for this repository take no source")
    for target in targets:
        p = Path(target)
        if not p.is_file():
            res.add("CRD-001", BLOCK, f"{target} does not exist")
            continue
        top = _top(p)
        if top is None:
            res.add("CRD-002", BLOCK, f"{target} is not in a git checkout: merge into the task worktree's copy")
            continue
        orig = p.with_name(p.name + ORIG)
        if not orig.exists():
            shutil.copy2(p, orig)
        _exclude(top, f"*{ORIG}")
        lines = orig.read_text(encoding="utf-8", errors="replace").splitlines()
        seen, updated = set(), []
        for i, line in enumerate(lines):
            m = LINE.match(line)
            if m and not line.lstrip().startswith(("#", "!")) and m.group(1) in values:
                key = m.group(1)
                sep = "=" if line.split(key, 1)[1].lstrip().startswith("=") else ":"
                lines[i] = f"{key}{sep}{values[key]}" if sep == "=" else f"{key}: {values[key]}"
                seen.add(key)
                updated.append(key)
        added = [k for k in values if k not in seen]
        lines += [f"{k}={values[k]}" for k in added]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        rel = p.resolve().relative_to(top.resolve()).as_posix()
        if git(top, "ls-files", "--error-unmatch", rel, check=False).strip():
            git(top, "update-index", "--skip-worktree", rel)
        res.add("CRD-004", INFO, f"{target}: {len(updated)} key(s) updated, {len(added)} added "
                f"({', '.join(added[:5])}{' ...' if len(added) > 5 else ''}); restore with `adlc creds restore`")
    return res.finish()


def restore(targets: list[str]) -> Result:
    res = Result("creds", inputs={"action": "restore", "targets": targets})
    for target in targets:
        p = Path(target)
        orig = p.with_name(p.name + ORIG)
        if not orig.is_file():
            res.add("CRD-003", BLOCK, f"no {orig.name} next to {target}: nothing to restore")
            continue
        shutil.move(str(orig), str(p))
        top = _top(p)
        if top:
            rel = p.resolve().relative_to(top.resolve()).as_posix()
            if git(top, "ls-files", "--error-unmatch", rel, check=False).strip():
                git(top, "update-index", "--no-skip-worktree", rel)
        res.add("CRD-004", INFO, f"{target}: original restored")
    return res.finish()
