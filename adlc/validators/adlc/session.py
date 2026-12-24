"""SessionStart hook: tell the assistant whether ADLC Framework applies to the repository the session opened in.

  adlc session-start        (run by hooks/hooks.json; reads CLAUDE_PROJECT_DIR, prints hook JSON, always exits 0)

- `.adlc/` present            -> ADLC Framework is active: follow the adlc skill, read the module's context
- no `.adlc/`                 -> silent: the plugin may be enabled for every repository, so it says nothing and
                                     its rails allow everything there (onboarding starts when the user asks for it)
- ADLC=off in the environment -> silent (one-session opt-out)
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import yaml

from . import workspace


def repo_top(start: Path) -> Path:
    r = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8")
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else start


def context(project_dir: str | None = None, env: dict | None = None) -> str | None:
    env = os.environ if env is None else env
    if str(env.get("ADLC", "")).lower() in ("off", "0", "false", "disabled"):
        return None
    top = repo_top(Path(project_dir or env.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
    if workspace.module_top(top) is None:
        return None
    cl = workspace.context_dir(top)
    if cl is None:
        return None
    module, roles = top.name, []
    idx = cl / "module.yaml"
    if idx.is_file():
        try:
            data = yaml.safe_load(idx.read_text(encoding="utf-8")) or {}
            module = data.get("module", module)
            roles = list((data.get("roles") or {}).keys())
        except yaml.YAMLError:
            pass
    roles = roles or sorted(p.name for p in cl.iterdir() if p.is_dir())
    where = ".adlc/" if cl == top / ".adlc" else f"{cl.as_posix()}/ (this is a task worktree; its base has no .adlc/)"
    return (f"ADLC Framework is ACTIVE for this repository (module {module}; context in {where}: {', '.join(roles) or 'no role folders'}). "
            "For any change to this repository (feature, bug fix, refactor, upgrade, migration, test automation, release, docs), "
            "use the adlc skill workflow: classify the task, create the manifest in .adlc-work/tasks/<task-id>/, ask the "
            "upstream base branch before branching, delegate to the ADLC Framework role agents, run the `adlc` validators, and ask "
            f"the user for every commit, push, PR and bug. Read {cl.as_posix()}/README.md first; the repository's own AGENTS.md / "
            "CLAUDE.md win where they are more specific. Questions and read-only explanations need no task. The user can turn "
            "ADLC Framework off for this repository in .claude/settings.local.json (\"enabledPlugins\": {\"adlc@mosip-labs\": false}) "
            "or for one session with ADLC=off.")


def task_brief(manifest_path: Path) -> str:
    """State, gates that are not passing, the last wait mark, and why a waiting task is waiting."""
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    state = doc.get("current_state") or "?"
    pending = [g.get("gate") for g in doc.get("gates") or []
               if g.get("status") not in ("PASS", "NOT_APPLICABLE", "WAIVED")]
    marks = doc.get("usage_marks") or []
    last = str(marks[-1].get("label") or "") if marks and isinstance(marks[-1], dict) else ""
    if not last.startswith("wait:"):
        last = ""                         # I75: an old wait mark, closed by a later step, is not why the task waits
    from . import models
    model = models.model_for(state, doc.get("risk_tier") or "", root=models.module_root(manifest_path))
    bits = [f"State {state}.", f"Model for {state}: {model}."]
    bits.append("Gates not passing: " + (", ".join(pending[:8]) if pending else "none") + ".")
    if last:
        bits.append(f"Last wait mark: {last}.")
    limits = [str(item.get("id")) for item in doc.get("known_limitations") or [] if isinstance(item, dict) and item.get("id")]
    if limits:
        bits.append("Open limitations: " + ", ".join(limits[:5]) + ".")
    from . import learn
    asked = learn.waiting(manifest_path)
    if asked:
        bits.append(f"{len(asked)} question(s) wait on the Learn board (adlc learn show).")
    if state == "WAITING_FOR_USER":
        bits.append(f"Waiting because resume_state is {doc.get('resume_state') or 'unset'}.")
    return " ".join(bits)


def run() -> int:
    try:
        text = context()
    except Exception:  # a hook must never break the session
        text = None
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
    return 0


MID_CHANGE = ("IMPLEMENTATION", "UNIT_TEST_EXECUTION", "IMPLEMENTATION_REVIEW", "DETERMINISTIC_VALIDATION",
              "COMPONENT_TEST_EXECUTION", "FRESH_CONTEXT_REVIEW", "SYSTEM_TEST_EXECUTION", "QUALITY_GATE",
              "FAILURE_TRIAGE", "COMMIT_PR")


def mid_change_note(cwd: str | None) -> str:
    """I161: another session on the same checkout described HEAD while a task had changed the working tree. Name the
    task, its state and the uncommitted files, so an answer says which version it describes."""
    from . import workspace
    from .gitio import git
    rows = []
    try:
        for tid, path, doc in __import__("adlc.task", fromlist=["_iter"])._iter():
            if doc.get("current_state") in MID_CHANGE and doc.get("outcome") not in workspace.TERMINAL_OUTCOMES:
                rows.append((tid, doc.get("current_state")))
    except (OSError, ValueError, RuntimeError):
        return ""
    if not rows:
        return ""
    try:
        status = git(cwd or ".", "status", "--porcelain", "--untracked-files=no")
    except (RuntimeError, OSError):
        status = ""
    files = [ln[3:].strip() for ln in status.splitlines() if ln[3:].strip() and "/.adlc" not in "/" + ln[3:]]
    tasks = ", ".join(f"{t} ({st})" for t, st in rows)
    shown = ", ".join(files[:8]) + (f" and {len(files) - 8} more" if len(files) > 8 else "")
    return (f"This checkout is mid-change: task {tasks}" + (f" has uncommitted edits to {shown}" if files else "")
            + ". When you describe code, say whether you read HEAD (git show HEAD:<file>) or the working tree.")
