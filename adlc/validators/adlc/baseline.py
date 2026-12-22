"""I155: a refactor's baseline unit run is taken from an earlier passing full run of the same files, not re-run.

A refactor or service consolidation enters IMPLEMENTATION only with evidence/baseline-unit.json, a passing unit run
on its base commit (BLN-001). A new task on a commit that another task in the same workspace just tested had to run
the whole suite again (ARCH-REVIEW-FIXES re-ran ~268 test classes, 20-30 minutes, on the commit SYNCDATA-INTO-ADMIN
had committed). Now the check first looks for a record it can reuse, in any task folder of the workspace:

- an `adlc run` unit record that passed, ran more than 0 tests, with no test filter (`-Dtest=`, `--tests`, ...) and
  no switched files, carrying `tree` (the git tree id of exactly what it tested, from 1.7.0 on);
- whose tree is the base commit's tree, or differs from it only in files that cannot change its result: inert files,
  files outside the module folder the run builds (EVD-019's rule), generated files, and files of a folder that was
  not a module of the run's pom (an old module deleted after the run).

The newest one is copied to evidence/baseline-unit.json with `reused_from`; nothing is re-run. A record without
`tree` (before 1.7.0) is never reused: its tested content cannot be proved equal to the base.

  BLN-002  baseline taken from an earlier run of the same files                                     INFO
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .gitio import CONTROL_ONLY, generated_patterns, git, path_ignored, top

FILTERED = re.compile(r"(?:^|\s)(?:-Dtest=|-Dtests=|-Dit\.test=|-Dgroups=|--tests\b|-k\s)")
MODULE = re.compile(r"<module>\s*([^<\s]+)\s*</module>")


def _cases(rec: dict) -> int:
    cases = rec.get("cases")
    if cases is None and rec.get("log") and Path(rec["log"]).is_file():
        from .evidence import case_counts
        cases = case_counts(Path(rec["log"]), None)
    return int((cases or {}).get("total") or 0)


def _usable(rec: dict) -> bool:
    if not isinstance(rec, dict) or rec.get("kind") != "unit" or rec.get("exit_code") not in (0, "0"):
        return False
    if not rec.get("tree") or rec.get("switched_paths") or rec.get("reused_from"):
        return False
    argv = rec.get("argv") or []
    command = " ".join(argv) if argv else str(rec.get("command") or "")
    return not FILTERED.search(command) and _cases(rec) > 0


def _modules(root: Path, ref: str, folder: str) -> set[str]:
    pom = f"{folder}/pom.xml" if folder else "pom.xml"
    text = git(root, "show", f"{ref}:{pom}", check=False)
    return {m.strip("/") for m in MODULE.findall(text)}


def _why_same(rec: dict, root: Path, base: str, repo: str) -> str:
    """The reason the record describes the base commit's files, or "" when it does not."""
    base_tree = git(root, "rev-parse", f"{base}^{{tree}}", check=False).strip()
    if not base_tree:
        return ""
    if rec["tree"] == base_tree:
        return "the same files"
    from .evidence import BUILD_FILES, _inert_patterns, input_root
    skip = generated_patterns(repo) + CONTROL_ONLY
    inert, folder = _inert_patterns(repo), input_root(rec, repo)
    modules = _modules(root, rec["tree"], folder) | _modules(root, base, folder)
    lines = git(root, "diff", "--name-status", "--no-renames", rec["tree"], base_tree, check=False)
    if not lines.strip():
        return ""
    kinds = set()
    for line in lines.splitlines():
        status, _, path = line.partition("\t")
        if not path or path_ignored(path, skip):
            continue
        if path_ignored(path, inert):
            kinds.add("inert files")
            continue
        inside = not folder or path == folder or path.startswith(folder + "/")
        if not inside and not path_ignored(path, BUILD_FILES):
            kinds.add(f"files outside {folder}/")
            continue
        rel = path[len(folder) + 1:] if folder else path
        top_dir = rel.split("/", 1)[0] if "/" in rel else ""
        if status == "D" and top_dir and top_dir not in modules and not path_ignored(path, BUILD_FILES):
            kinds.add(f"files of {(folder + '/' if folder else '') + top_dir}/, not a module of the run")
            continue
        return ""
    return "the same files except " + ", ".join(sorted(kinds)) if kinds else "the same files"


def find(manifest_path: str, bases: list[str], repo: str) -> tuple[Path, dict, str] | None:
    """The newest reusable record for one of `bases`: (its path, the record, why it describes the base)."""
    tasks = Path(manifest_path).resolve().parent.parent
    try:
        root = top(repo)
    except (RuntimeError, OSError):
        return None
    found = []
    for f in tasks.glob("*/evidence/*.json"):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not _usable(rec):
            continue
        for base in bases:
            why = _why_same(rec, root, base, repo)
            if why:
                found.append((str(rec.get("started_at") or ""), f, rec, base, why))
                break
    if not found:
        return None
    _, f, rec, base, why = max(found, key=lambda x: x[0])
    return f, dict(rec, reused_base=base), why


def reuse(manifest_path: str, bases: list[str], repo: str) -> tuple[Path, str] | None:
    """Copy the reusable record to <task>/evidence/baseline-unit.json; (source path, reason) or None."""
    hit = find(manifest_path, bases, repo)
    if not hit:
        return None
    src, rec, why = hit
    base = rec.pop("reused_base")
    out = dict(rec, role="baseline", reused_from=str(src), reused_from_commit=rec.get("commit"), reused_why=why,
               commit=base)
    dest = Path(manifest_path).resolve().parent / "evidence" / "baseline-unit.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    return src, why
