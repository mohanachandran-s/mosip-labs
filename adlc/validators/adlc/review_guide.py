"""A reviewer's map of a change: which files moved, which are new, and why each new or edited source file exists.

  adlc review-guide --repo <dir> --base <ref> --out <task>/packets/reviewer-guide.md [--why <reasons.yaml>]

I145: after SYNCDATA-INTO-ADMIN's PR went up, the person spent about 2.5 hours asking why each new class existed and
whether files had moved or were new. GitHub shows a large consolidation commit as hundreds of added and deleted
files, because git gives up on rename detection past its limit. This command compares content instead:

  moved, unchanged   an added file with the same bytes as a deleted one
  moved and edited   an added file with the same name as a deleted one and at least half its lines alike
  new                an added file with no such source
  edited             a file changed in place
  deleted            a deleted file nothing was moved from

`--why` is a YAML or JSON map `path: one line on why it exists / what breaks without it`, written by the agent that made
the change. Its lines fill the guide's "Why" column. The guide goes into the PR description (or is linked from it) at
COMMIT_PR, so a reviewer reads the reasons before the diff.

  RVG-001  a new or edited main source file has no line in --why                    WARN
  RVG-002  the guide was written: counts per group                                  INFO
  RVG-003  --why names a path that is not in the change                             WARN
  RVG-004  the base cannot be read                                                  BLOCK
"""
from __future__ import annotations

import difflib
from collections import defaultdict
from pathlib import Path, PurePosixPath

from .gitio import changed_files, git, top
from .result import BLOCK, INFO, WARN, Result

SOURCE_EXT = (".java", ".kt", ".scala", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".cs", ".rb", ".php")
SIMILAR = 0.5


def _is_test(path: str) -> bool:
    parts = path.lower().split("/")
    return any(p in ("test", "tests", "src-test", "__tests__", "testdata") for p in parts[:-1]) or \
        parts[-1].startswith("test_") or parts[-1].endswith(("test.java", "tests.java", "it.java", "_test.py", ".spec.ts"))


def is_main_source(path: str) -> bool:
    """Product code a reviewer must understand: a source file outside test folders."""
    return path.lower().endswith(SOURCE_EXT) and not _is_test(path)


def _base_bytes(root: Path, base: str, path: str) -> bytes:
    import subprocess
    r = subprocess.run(["git", "-C", str(root), "show", f"{base}:{path}"], capture_output=True)
    return r.stdout if r.returncode == 0 else b""


def _base_blob_ids(root: Path, base: str, paths: list[str]) -> dict[str, str]:
    want = set(paths)
    out = {}
    for line in git(root, "ls-tree", "-r", "--full-tree", base).splitlines():
        meta, _, name = line.partition("\t")
        if name in want:
            out[name] = meta.split()[2]
    return out


def _work_blob_ids(root: Path, paths: list[str]) -> dict[str, str]:
    """Blob ids of working files as `git add` would store them (clean filters and line endings applied)."""
    import subprocess
    files = [p for p in paths if (root / p).is_file()]
    if not files:
        return {}
    r = subprocess.run(["git", "-C", str(root), "hash-object", "--stdin-paths"], input="\n".join(files) + "\n",
                       capture_output=True, text=True, encoding="utf-8")
    ids = r.stdout.split() if r.returncode == 0 else []
    return dict(zip(files, ids)) if len(ids) == len(files) else {}


def _now_bytes(root: Path, path: str) -> bytes:
    f = root / path
    try:
        return f.read_bytes() if f.is_file() else b""
    except OSError:
        return b""


def _lines(data: bytes) -> list[str] | None:
    if b"\0" in data[:8000]:
        return None
    return data.decode("utf-8", "replace").splitlines()


def _counts(old: list[str], new: list[str]) -> tuple[int, int]:
    plus = minus = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            minus += i2 - i1
        if tag in ("replace", "insert"):
            plus += j2 - j1
    return plus, minus


def _ratio(old: list[str], new: list[str]) -> float:
    m = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return m.ratio() if m.quick_ratio() >= SIMILAR else 0.0


def _numstat(root: Path, base: str) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for line in git(root, "diff", "--numstat", "--no-renames", base).splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            out[parts[2]] = (int(parts[0]), int(parts[1]))
    return out


def classify(repo: str, base: str) -> dict:
    """{'moved': [(new, old)], 'moved_edited': [(new, old, plus, minus)], 'new': [path], 'edited': [(path, plus,
    minus)], 'deleted': [path]}, from content, not git's rename detection."""
    root = Path(top(repo))
    status = changed_files(repo, base)
    added = sorted(p for p, s in status.items() if s in ("A", "R"))
    deleted = sorted(p for p, s in status.items() if s == "D")
    edited_paths = sorted(p for p, s in status.items() if s == "M")
    gone = {p: _base_bytes(root, base, p) for p in deleted}
    # git's blob ids, not raw bytes: a Windows checkout (core.autocrlf) has CRLF on disk and LF in the object store
    base_ids = _base_blob_ids(root, base, deleted)
    now_ids = _work_blob_ids(root, added)
    by_hash: dict[str, list[str]] = defaultdict(list)
    by_name: dict[str, list[str]] = defaultdict(list)
    for p in deleted:
        by_hash[base_ids.get(p, "")].append(p)
        by_name[PurePosixPath(p).name].append(p)
    used: set[str] = set()
    out: dict = {"moved": [], "moved_edited": [], "new": [], "edited": [], "deleted": []}
    for p in added:
        data = _now_bytes(root, p)
        same = [q for q in by_hash.get(now_ids.get(p) or "-", []) if q not in used]
        if same and data:
            src = min(same, key=lambda q: (PurePosixPath(q).name != PurePosixPath(p).name, q))
            used.add(src)
            out["moved"].append((p, src))
            continue
        new_lines, best = _lines(data), None
        if new_lines is not None:
            for q in by_name.get(PurePosixPath(p).name, []):
                if q in used:
                    continue
                old_lines = _lines(gone[q])
                if old_lines is None:
                    continue
                r = _ratio(old_lines, new_lines)
                if r >= SIMILAR and (best is None or r > best[0]):
                    best = (r, q, old_lines)
        if best:
            used.add(best[1])
            plus, minus = _counts(best[2], new_lines)
            out["moved_edited"].append((p, best[1], plus, minus))
        else:
            out["new"].append(p)
    stat = _numstat(root, base)
    for p in edited_paths:
        plus, minus = stat.get(p, (0, 0))
        out["edited"].append((p, plus, minus))
    out["deleted"] = [p for p in deleted if p not in used]
    return out


def _folder_moves(pairs: list[tuple[str, str]]) -> list[tuple[str, str, int]]:
    """Moved files grouped by the folder they left and the folder they went to (the part before the common tail)."""
    groups: dict[tuple[str, str], int] = defaultdict(int)
    for new, old in pairs:
        a, b = old.split("/"), new.split("/")
        k = 0
        while k < min(len(a), len(b)) - 1 and a[-1 - k] == b[-1 - k]:
            k += 1
        groups[("/".join(a[:len(a) - k]) or ".", "/".join(b[:len(b) - k]) or ".")] += 1
    return sorted(((o, n, c) for (o, n), c in groups.items()), key=lambda t: (-t[2], t[0]))


def _load_why(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    import yaml
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("--why must be a map of path: reason")
    return {str(k).replace("\\", "/").strip(): " ".join(str(v).split()) for k, v in data.items() if v}


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render(groups: dict, why: dict[str, str], base: str) -> str:
    n = {k: len(v) for k, v in groups.items()}
    lines = [f"# Reviewer guide (compared with `{base}`)", "",
             "Files are grouped by comparing their content, because GitHub lists a large move as added and deleted "
             "files.", "",
             "| Group | Files | What to read |", "|---|---|---|",
             f"| Moved, unchanged | {n['moved']} | Nothing: same content at a new path |",
             f"| Moved and edited | {n['moved_edited']} | The edits only (`git diff -M` against the old path) |",
             f"| New | {n['new']} | The whole file; the Why column says why it exists |",
             f"| Edited in place | {n['edited']} | The diff |",
             f"| Deleted | {n['deleted']} | That nothing still needs them |", ""]
    if groups["moved"]:
        lines += ["## Moved, unchanged", "", "| From | To | Files |", "|---|---|---|"]
        lines += [f"| `{o}` | `{t}` | {c} |" for o, t, c in _folder_moves(groups["moved"])]
        lines.append("")
    if groups["moved_edited"]:
        lines += ["## Moved and edited", "", "| File | Moved from | Lines +/- | Why |", "|---|---|---|---|"]
        lines += [f"| `{p}` | `{o}` | +{a} / -{d} | {_cell(why.get(p, ''))} |" for p, o, a, d in groups["moved_edited"]]
        lines.append("")
    for title, rows in (("New source", [p for p in groups["new"] if is_main_source(p)]),
                        ("New tests and other files", [p for p in groups["new"] if not is_main_source(p)])):
        if rows:
            lines += [f"## {title}", "", "| File | Why |", "|---|---|"]
            lines += [f"| `{p}` | {_cell(why.get(p, ''))} |" for p in rows]
            lines.append("")
    if groups["edited"]:
        lines += ["## Edited in place", "", "| File | Lines +/- | Why |", "|---|---|---|"]
        lines += [f"| `{p}` | +{a} / -{d} | {_cell(why.get(p, ''))} |" for p, a, d in groups["edited"]]
        lines.append("")
    if groups["deleted"]:
        lines += ["## Deleted", "", "| File | Why |", "|---|---|"]
        lines += [f"| `{p}` | {_cell(why.get(p, ''))} |" for p in groups["deleted"]]
        lines.append("")
    return "\n".join(lines)


def run(repo: str, base: str, out: str | None = None, why_file: str | None = None) -> Result:
    res = Result("review-guide", inputs={"repo": repo, "base": base, "out": out or "", "why": why_file or ""})
    try:
        groups = classify(repo, base)
    except RuntimeError as e:
        res.add("RVG-004", BLOCK, f"cannot compare with {base}: {e}")
        return res.finish()
    try:
        why = _load_why(why_file)
    except (OSError, ValueError) as e:
        res.add("RVG-003", WARN, f"--why not read: {e}")
        why = {}
    needs = [p for p in groups["new"] if is_main_source(p)]
    needs += [p for p, _o, _a, _d in groups["moved_edited"] if is_main_source(p)]
    needs += [p for p, _a, _d in groups["edited"] if is_main_source(p)]
    missing = [p for p in needs if not why.get(p)]
    if missing:
        res.add("RVG-001", WARN, f"{len(missing)} new or edited source file(s) have no reason in --why: "
                + ", ".join(missing[:8]) + (", …" if len(missing) > 8 else ""),
                remediation="add `path: why it exists, what breaks without it` for each to the --why file")
    known = {p for p, *_ in groups["moved_edited"]} | set(groups["new"]) | {p for p, *_ in groups["edited"]} \
        | set(groups["deleted"]) | {p for p, _ in groups["moved"]}
    extra = sorted(set(why) - known)
    if extra:
        res.add("RVG-003", WARN, "--why names paths that are not in the change: " + ", ".join(extra[:5]))
    text = render(groups, why, base)
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text + "\n", encoding="utf-8")
    res.add("RVG-002", INFO, "moved {moved}, moved and edited {moved_edited}, new {new}, edited {edited}, deleted "
            "{deleted}".format(**{k: len(v) for k, v in groups.items()}) + (f"; written to {out}" if out else ""))
    res.inputs["counts"] = {k: len(v) for k, v in groups.items()}
    return res.finish()
