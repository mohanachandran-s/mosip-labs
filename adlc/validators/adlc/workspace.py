"""Where a task's records live.

- ADLC_TASKS=<dir>                        explicit (tests, CI)
- a repository with a `.adlc/` folder    <main clone>/.adlc-work/tasks/  (also from inside a task worktree:
                                              the main clone is found through git's common dir, so one clone has one
                                              task list)
- any other git clone (not yet onboarded)      <main clone>/.adlc-work/tasks/  (`task new` adds `.adlc-work/`
                                              to .git/info/exclude)
- outside any git clone, or in the ADLC Framework   <core>/tasks/
  source clone itself

A task worktree (<main clone>/.adlc-work/worktrees/<id>) is cut from the upstream base, which usually has no `.adlc/`.
It is still an active ADLC Framework checkout: the module's context is found by `context_dir`, never copied into it (ADR-0009).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

CORE = Path(__file__).resolve().parents[2]


def _git(start: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(start), *args], capture_output=True, text=True, encoding="utf-8", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def module_top(cwd: str | os.PathLike | None = None) -> Path | None:
    """The repository root when it carries `.adlc/` (ADLC Framework is active there), else None."""
    start = Path(cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if not start.is_dir():
        start = start.parent
    top = _git(start, "rev-parse", "--show-toplevel")
    if top and ((Path(top) / ".adlc").is_dir() or _task_worktree(Path(top))):
        return Path(top)
    return None


def _task_worktree(top: Path) -> bool:
    """`top` is a checkout under <main clone>/.adlc-work/worktrees/ of a clone that keeps ADLC Framework tasks."""
    work = main_clone(top) / ".adlc-work"
    try:
        return (work / "tasks").is_dir() and top.resolve().is_relative_to((work / "worktrees").resolve())
    except OSError:
        return False


def module_config(cwd: str | os.PathLike | None = None) -> dict:
    """`.adlc/module.yaml` for this checkout, or {} when there is none or it does not parse."""
    ctx = context_dir(cwd)
    if ctx is None or not (ctx / "module.yaml").is_file():
        return {}
    try:
        import yaml
        data = yaml.safe_load((ctx / "module.yaml").read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def context_dir(cwd: str | os.PathLike | None = None, doc: dict | None = None) -> Path | None:
    """The module's `.adlc/` folder: this checkout's, else the one the task recorded, the main clone's, or the
    newest other task worktree's (the base branch may not carry it yet while onboarding is under review)."""
    start = Path(cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if not start.is_dir():
        start = start.parent
    top = Path(_git(start, "rev-parse", "--show-toplevel") or start)
    for here in (start, top):
        if (here / ".adlc").is_dir():
            return here / ".adlc"
    recorded = ((doc or {}).get("workspace") or {}).get("context_dir")
    if recorded and Path(recorded).is_dir():
        return Path(recorded)
    main = main_clone(top)
    if (main / ".adlc").is_dir():
        return main / ".adlc"
    found = [(p.stat().st_mtime, p) for p in (main / ".adlc-work" / "worktrees").glob("*/.adlc/module.yaml")]
    return max(found)[1].parent if found else None


def main_clone(top: Path) -> Path:
    common = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    p = Path(common) if common else None
    return p.parent if p and p.name == ".git" else top


def tasks_root(cwd: str | os.PathLike | None = None) -> Path:
    env = os.environ.get("ADLC_TASKS")
    if env:
        return Path(env)
    top = module_top(cwd)
    if top:
        return main_clone(top) / ".adlc-work" / "tasks"
    start = Path(cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    git_top = _git(start if start.is_dir() else start.parent, "rev-parse", "--show-toplevel")
    if git_top and not _is_adlc_source(Path(git_top)):
        # Any other git clone keeps its tasks, onboarded or not: <core>/tasks is the plugin cache, lost on update.
        return main_clone(Path(git_top)) / ".adlc-work" / "tasks"
    return CORE / "tasks"


def _is_adlc_source(top: Path) -> bool:
    """`top` is the clone ADLC Framework itself runs from (developing ADLC Framework): its tasks stay in <core>/tasks."""
    try:
        return CORE.resolve().is_relative_to(top.resolve())
    except OSError:
        return False


def disabled(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return str(env.get("ADLC", "")).lower() in ("off", "0", "false", "disabled")


TERMINAL_STATES = {"DONE"}
TERMINAL_OUTCOMES = {"SUCCESS", "FAILED", "BLOCKED", "ESCALATED"}


def active_file(root: str | os.PathLike | None = None, cwd: str | os.PathLike | None = None) -> Path:
    """`.adlc-work/active-task` (in a task root outside a module clone: <root>/active-task)."""
    root = Path(root) if root else tasks_root(cwd)
    return root.parent / "active-task" if root.parent.name == ".adlc-work" else root / "active-task"


def worktree_task(cwd: str | os.PathLike | None = None) -> str:
    """B227: the task whose worktree this process runs in ('' outside one). A worktree already selects its task, and
    the active-task file is the main checkout's: REVIEW-ROUND-3's and CONFIG-FILES-SPLIT's sessions ran `adlc resume`
    in their worktrees and rewrote the file REVIEW-ROUND-2's session (main checkout) is guarded by."""
    start = Path(cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    top = _git(start if start.is_dir() else start.parent, "rev-parse", "--show-toplevel")
    if top and _task_worktree(Path(top)):
        return Path(top).name.removesuffix("-base")
    return ""


def set_active(task_id: str, cwd: str | os.PathLike | None = None) -> bool:
    """Write the active-task file, except from inside a task worktree (B227). True when written."""
    if worktree_task(cwd):
        return False
    active_file().write_text(task_id + "\n", encoding="utf-8")
    return True


def _open_manifest(path: Path) -> bool:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return doc.get("current_state") not in TERMINAL_STATES and doc.get("outcome") not in TERMINAL_OUTCOMES


def active_manifest(tasks_dir: str | os.PathLike | None = None,
                    cwd: str | os.PathLike | None = None) -> tuple[Path | None, str]:
    """The task the rails apply to, and why. Most specific first: ADLC_TASK_MANIFEST (this process), the task whose
    worktree the session runs in, `adlc task activate`, and only then the newest open manifest."""
    env = os.environ.get("ADLC_TASK_MANIFEST", "").strip()
    if env:
        return (Path(env), "env") if Path(env).is_file() else (None, "env")
    root = Path(tasks_dir) if tasks_dir else tasks_root(cwd)
    if not root.is_dir():
        return None, ""
    start = Path(cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    top = _git(start if start.is_dir() else start.parent, "rev-parse", "--show-toplevel")
    if top and _task_worktree(Path(top)):
        name = Path(top).name
        for task in (name, name.removesuffix("-base")):
            p = root / task / "task-manifest.json"
            if p.is_file() and _open_manifest(p):
                return p, "worktree"
    try:
        chosen = active_file(root).read_text(encoding="utf-8").strip()
    except OSError:
        chosen = ""
    if chosen:
        p = root / chosen / "task-manifest.json"
        if p.is_file() and _open_manifest(p):
            return p, "active-task"
    found = [(p.stat().st_mtime, p) for p in root.glob("*/task-manifest.json") if _open_manifest(p)]
    return (max(found)[1], "newest") if found else (None, "")
