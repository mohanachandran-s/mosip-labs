"""I185: the comments-only lane. A change whose every file differs from the base only in comments and layout cannot
change what is built or what the tests see, so the build, unit, component and full-regression gates and the second
(fresh-context) review have nothing to measure. REVIEW-ROUND-3 removed MPL headers from 572 files and still needed a
full suite waiver, two gate exceptions, an allow-list entry and a budget raised to 6M for two reviews of comments.

The lane is decided by this check, never by judgement: each changed file is compared with its base content after
comments are removed (outside string literals) and whitespace is made one space. A new, deleted or renamed file, a
binary file, Python (indentation is code) or a file type with no known comment syntax is code, and the lane does not
apply.

  CMT-001  INFO   every changed file is comments only: the lane applies
  CMT-002  INFO   the lane does not apply: the files that change code
  CMT-003  WARN   the task's budget is sized for code; a comments-only task needs far less
"""
from __future__ import annotations

import re
from pathlib import Path

from .gitio import git
from .result import BLOCK, INFO, WARN, Result

C_LIKE = (".java", ".kt", ".kts", ".groovy", ".scala", ".js", ".jsx", ".ts", ".tsx", ".go", ".c", ".h", ".cpp",
          ".cs", ".swift", ".dart", ".rs")
MARKUP = (".xml", ".html", ".htm", ".xsd", ".wsdl", ".vm", ".ftl")
HASH = (".properties", ".yaml", ".yml", ".sh", ".conf", ".cfg", ".toml", ".dockerignore", ".gitignore")
SQL = (".sql",)
LANE_GATES = ("build", "unit_tests", "component_tests", "full_regression")
LANE_REVIEWS = ("fresh_context_review",)
LANE_BUDGET = 1_000_000


def _kind(path: str) -> str:
    name = path.lower()
    if name.endswith(C_LIKE):
        return "c"
    if name.endswith(MARKUP):
        return "markup"
    if name.endswith(HASH) or Path(name).name == "dockerfile":
        return "hash"
    if name.endswith(SQL):
        return "sql"
    return ""


def _markup(src: str) -> str:
    return " ".join(re.sub(r"<!--.*?-->", "", src, flags=re.S).split())


def _lines_without(src: str, mark: str) -> str:
    """Whole-line comments only: a `#` after a value may be data (a URL fragment, a colour), so it stays. Line
    indentation stays too (YAML)."""
    return "\n".join(line.rstrip() for line in src.splitlines() if line.strip() and not line.lstrip().startswith(mark))


def code_of(path: str, src: str) -> str | None:
    """The file's code with comments and layout removed, or None when this file type has no known comment syntax."""
    kind = _kind(path)
    if kind == "c":
        from .test_integrity import _code
        return _code(src)
    if kind == "markup":
        return _markup(src)
    if kind == "hash":
        return _lines_without(src, "#")
    if kind == "sql":
        from .test_integrity import _code
        return _code(_lines_without(src, "--"))
    return None


def _changes(repo: str, base: str) -> list[tuple[str, str]]:
    rows = []
    for line in git(repo, "diff", "--name-status", "--no-renames", base).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            rows.append((parts[0][:1], parts[-1]))
    rows += [("A", p) for p in git(repo, "ls-files", "--others", "--exclude-standard").splitlines() if p]
    return rows


def classify(repo: str, base: str) -> tuple[list[str], list[str]]:
    """(files that change only comments, files that change code) between `base` and the working tree."""
    comments, code = [], []
    for status, path in _changes(repo, base):
        if path.startswith((".adlc-work/", ".adlc/")):
            continue                                   # ADLC's own task and module records, never product
        if status != "M":
            code.append(path)
            continue
        try:
            old = git(repo, "show", f"{base}:{path}")
            new = (Path(repo) / path).read_text(encoding="utf-8")
        except (RuntimeError, OSError, UnicodeDecodeError):
            code.append(path)
            continue
        a, b = code_of(path, old), code_of(path, new)
        (comments if a is not None and a == b else code).append(path)
    return comments, code


def _repo_base(doc: dict) -> tuple[str, str]:
    from .review_round import review_base
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        if entry.get("role", "primary") in ("primary", "dependency") and entry.get("path"):
            path = entry["path"]
            return path, review_base(doc, path) or entry.get("base_ref") or ""
    return "", ""


_CACHE: dict[tuple, bool] = {}


def applies(doc: dict) -> bool:
    """The lane applies to this task now: at least one changed file and every one of them comments only."""
    path, base = _repo_base(doc)
    if not path or not base or not Path(path).is_dir():
        return False
    try:
        from .gitio import worktree_digest
        key = (path, base, git(path, "rev-parse", "HEAD").strip(), worktree_digest(path))
    except (RuntimeError, OSError):
        return False
    if key not in _CACHE:
        try:
            comments, code = classify(path, base)
        except RuntimeError:
            comments, code = [], ["(git failed)"]
        _CACHE[key] = bool(comments) and not code
    return _CACHE[key]


def run(manifest_path: str) -> Result:
    import json
    res = Result("comment-only", inputs={"manifest": manifest_path})
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Result.not_run("comment-only", f"cannot read manifest: {e}")
    path, base = _repo_base(doc)
    if not path or not base:
        return Result.not_run("comment-only", "the task names no repository with a base commit")
    try:
        comments, code = classify(path, base)
    except RuntimeError as e:
        return Result.not_run("comment-only", str(e))
    if comments and not code:
        res.add("CMT-001", INFO, f"{len(comments)} file(s) change only comments against {base[:12]}: build, unit, "
                                 "component and full-regression gates and the fresh-context review have nothing to "
                                 "measure and pass by this check; one code review checks the files against the plan")
        try:
            from .usage import load_budget
            budget = load_budget(doc)["per_task"]
        except Exception:
            budget = 0
        if budget and budget > LANE_BUDGET:
            res.add("CMT-003", WARN, f"budget {budget:,} is sized for code; a comments-only task needs about "
                                     f"{LANE_BUDGET:,}",
                    remediation=f"adlc budget set --id {doc.get('task_id')} --per-task {LANE_BUDGET} --approver <person> "
                                f"--reason \"comments only (CMT-001)\"")
    elif not comments and not code:
        res.add("CMT-002", INFO, f"no file changed against {base[:12]}")
    else:
        shown = ", ".join(code[:8]) + (" ..." if len(code) > 8 else "")
        res.add("CMT-002", INFO, f"{len(code)} file(s) change code, so the normal workflow applies: {shown}")
    res.inputs.update(base=base, comment_files=len(comments), code_files=len(code))
    return res.finish()


__all__ = ["applies", "classify", "code_of", "run", "LANE_GATES", "LANE_REVIEWS", "BLOCK"]
