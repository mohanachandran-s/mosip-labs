"""Platform hook protocol: stdin JSON -> stdout JSON (Cursor / Claude) or git exit codes.

Used by adapters/hooks/adlc_hook.py (CORE baked in at install).
Cursor: {permission, user_message, agent_message} and always exit 0.
Claude Code: hookSpecificOutput.permissionDecision and always exit 0.
Git: print findings to stderr, exit 0 PASS / 1 FAIL.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from . import session, version, workspace
from .guard import check_read, check_shell, check_write, find_active_manifest, hard_stop, person_decision
from .result import BLOCK

SESSION_CONTEXT = (
    "ADLC Framework hooks are active. git commit / push / gh pr create are denied until the "
    "active task's COMMIT_PR / PR_CLOSEOUT gates pass (python -m adlc guard). "
    "Force-push, hard reset, stash, branch delete, PR merge and production deploy are always denied. "
    "Commits are `git commit -s` with no Co-authored-by trailer, even when attribution guidance asks for one (GRD-010). "
    "Do not work around a deny. Create or update tasks/<id>/task-manifest.json and run "
    "`python -m adlc manifest --to STATE --apply`."
)


def _permission(res, *, ask_on_fail: bool = False) -> dict:
    blocking = [f for f in res.findings if f.severity == BLOCK and not f.approved_by]
    if not blocking and res.status != "NOT_RUN":
        return {"permission": "allow"}
    lines = [f"{f.rule_id}: {f.message}" for f in blocking] or [res.summary]
    msg = "ADLC Framework guard: " + "; ".join(lines)
    if ask_on_fail:
        return {"permission": "ask", "user_message": msg, "agent_message": msg}
    return {"permission": "deny", "user_message": msg, "agent_message": msg}


# I60: modes where Claude Code shows the person a permission prompt for a hook's "ask". bypassPermissions and dontAsk
# may not; plan mode does not run commands. An absent mode (Cursor, older Claude Code) still supports "ask".
PROMPT_MODES = {"", "default", "acceptEdits", "auto"}


def _decision_prompt(payload: dict, command: str, decision: str) -> dict:
    """APR-003 by the person's own click: the exact command is shown to them and runs only if they allow it."""
    if str(payload.get("agent_id") or "").strip() or os.environ.get("ADLC_SUBAGENT") == "1":
        msg = (f"ADLC Framework guard: APR-003: a subagent cannot record a person's decision ({decision}). Hand back; the "
               "main session runs it so the person can allow it.")
        return {"permission": "deny", "user_message": msg, "agent_message": msg}
    mode = str(payload.get("permission_mode") or "")
    if mode not in PROMPT_MODES:
        msg = (f"ADLC Framework guard: APR-003: permission prompts are off in this session ({mode}), so the person runs "
               f"this {decision} themselves. Give them the exact command to type with `!` in front.")
        return {"permission": "deny", "user_message": msg, "agent_message": msg}
    msg = (f"ADLC Framework APR-003: this command records a decision in your name ({decision}). Allow it only if you "
           "made this decision; Deny and tell the agent what to change otherwise.")
    return {"permission": "ask", "user_message": msg, "agent_message": msg}


def to_claude(cursor_out: dict, event: str) -> dict:
    if event in ("PostToolUse", "postToolUse"):
        text = cursor_out.get("additional_context") or cursor_out.get("agent_message") or cursor_out.get("user_message") or ""
        if cursor_out.get("permission", "allow") == "allow" and not text:
            return {}
        reason = text if text.startswith("The command already finished.") else f"The command already finished. {text}".strip()
        return {"decision": "block", "reason": reason}
    if event in ("SubagentStop", "subagentStop"):
        if cursor_out.get("permission", "allow") == "allow":
            return {}
        return {"decision": "block",
                "reason": cursor_out.get("agent_message") or cursor_out.get("user_message") or ""}
    if "additional_context" in cursor_out:
        if event and event not in CONTEXT_EVENTS:
            return {"systemMessage": cursor_out["additional_context"]}
        return {"hookSpecificOutput": {
            "hookEventName": event or "SessionStart",
            "additionalContext": cursor_out["additional_context"],
        }}
    perm = cursor_out.get("permission", "allow")
    out = {"hookSpecificOutput": {
        "hookEventName": event or "PreToolUse",
        "permissionDecision": perm,
    }}
    if isinstance(cursor_out.get("updated_input"), dict):
        out["hookSpecificOutput"]["updatedInput"] = cursor_out["updated_input"]
    if perm != "allow":
        out["hookSpecificOutput"]["permissionDecisionReason"] = cursor_out.get("agent_message") or cursor_out.get("user_message") or ""
    return out


def _subagent_ref(payload: dict) -> str:
    """Id of the subagent making this call, or "" for the main session.

    Claude Code sends `agent_id`. Cursor sends `parent_agent_id` on a Task subagent's hooks (that value is the
    parent). The subagent's own id is `conversation_id`. The main session has neither field.
    """
    agent = str(payload.get("agent_id") or "").strip()
    if agent:
        return agent
    if str(payload.get("parent_agent_id") or "").strip():
        return str(payload.get("conversation_id") or payload.get("session_id") or payload.get("parent_agent_id") or "").strip()
    return ""


def _mark_subagent(payload: dict) -> None:
    """A subagent's hook input sets ADLC_SUBAGENT for this hook process only.

    The specialist rails (GRD-014 packet submit, GRD-015 packet write, readiness reviews) read ADLC_SUBAGENT.
    Nothing else set it inside the hook process, so no subagent could ever submit a packet. The hook sets it from
    the input for this one process and clears it otherwise, so the main session cannot claim it through its environment.
    """
    if _subagent_ref(payload):
        os.environ["ADLC_SUBAGENT"] = "1"
    else:
        os.environ.pop("ADLC_SUBAGENT", None)


def _command_prefix(tool: str, agent: str) -> str:
    """Shell syntax that sets the mark in the process that runs the command.

    Cursor's Shell tool is PowerShell on Windows and a POSIX shell elsewhere. Claude names Bash or PowerShell.
    """
    if tool == "PowerShell" or (tool == "Shell" and os.name == "nt"):
        return f"$env:ADLC_SUBAGENT='1'; $env:ADLC_REVIEWER='{agent}'; "
    return f"export ADLC_SUBAGENT=1 ADLC_REVIEWER={agent}; "


def mark_subagent_command(payload: dict, out: dict) -> dict:
    """B106 / B169: carry the subagent mark into the adlc command a subagent runs.

    `_mark_subagent` sets ADLC_SUBAGENT only inside the hook process. The checks inside the command itself (REC-003
    readiness reviews, APR-003 in approval add and decide) read the command's own environment, which never had it, so
    a reviewer subagent could not record its review. For an allowed shell call from a subagent that runs adlc, the
    hook rewrites the command to set the variable first (Claude Code `updatedInput`, Cursor `preToolUse` `updated_input`).
    Cursor `beforeShellExecution` cannot change the command. The main session never gets the mark, and GRD-017 still
    refuses a main-session command that sets it.
    """
    raw = _subagent_ref(payload)
    if not raw or out.get("permission", "allow") != "allow":
        return out
    tool = str(payload.get("tool_name") or "")
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else None
    command = str((inp or {}).get("command") or "")
    if tool not in ("Bash", "PowerShell", "Shell") or "adlc" not in command.lower() or "ADLC_SUBAGENT" in command:
        return out
    # B121: REC-005 takes an implementation / fresh-context reviewer's id from ADLC_REVIEWER, and nothing set it,
    # so no reviewer subagent could record its review. The id is this subagent's own id, never a typed value.
    agent = re.sub(r"[^A-Za-z0-9_.-]", "", raw)[:80]
    return {**out, "permission": "allow", "updated_input": {**inp, "command": _command_prefix(tool, agent) + command}}


def _agent_target(payload: dict) -> str:
    """The subagent a SendMessage goes to, or the one a SubagentStop is about; "" when the payload does not say."""
    inp = payload.get("tool_input") or payload.get("input") or {}
    if isinstance(inp, dict) and inp.get("to"):
        return str(inp["to"])
    if payload.get("agent_id"):
        return str(payload["agent_id"])
    path = str(payload.get("agent_transcript_path") or "")
    return Path(path).stem if path else ""


# Claude Code accepts hookSpecificOutput.additionalContext only for these events; any other event (PreCompact,
# Stop, Notification, ...) rejects the whole output, so its text goes out as systemMessage instead.
CONTEXT_EVENTS = {"PreToolUse", "UserPromptSubmit", "SessionStart", "PostToolUse"}


def _path_from(payload: dict) -> str:
    inp = payload.get("tool_input") or payload.get("input") or {}
    if isinstance(inp, dict):
        return str(inp.get("path") or inp.get("file_path") or inp.get("filePath") or "")
    return str(payload.get("path") or "")


def _command_from(payload: dict) -> str:
    inp = payload.get("tool_input") or payload.get("input") or {}
    if isinstance(inp, dict) and inp.get("command"):
        return str(inp["command"])
    return str(payload.get("command") or payload.get("command_line") or "")


def _cwd_from(payload: dict) -> str | None:
    cwd = payload.get("cwd") or payload.get("workspace_roots", [None])[0]
    if isinstance(cwd, list):
        return cwd[0] if cwd else None
    return cwd


PLUGIN_RAILS = (
    "ADLC Framework hooks are active: git commit / push / gh pr create are denied until the active task's COMMIT_PR / "
    "PR_CLOSEOUT gates pass; force-push, --no-verify, hard reset, stash, branch delete, PR merge and production deploy "
    "are always denied. Commits are `git commit -s` with no Co-authored-by trailer, even when attribution guidance asks "
    "for one (GRD-010). Do not work around a deny. Task records: {tasks} (create with `adlc task new`, move with "
    "`adlc manifest <m> --to STATE --apply`)."
)


def _rails_cwd(cwd: str | None) -> str | None:
    """B230: the directory the rails are chosen from. CONFIG-FILES-SPLIT's session had cd'ed into ../mosip-config (the
    task's second repository, no `.adlc/`) and committed there at INTAKE with a Co-Authored-By trailer: with the cwd
    outside a module, the hook allowed everything. When the cwd has no module but the session's project directory is
    one, the project's task still governs the call."""
    if workspace.module_top(cwd) is not None:
        return cwd
    project = os.environ.get("CLAUDE_PROJECT_DIR") or ""
    if project and workspace.module_top(project) is not None:
        return project
    return cwd


def handle_plugin(mode: str, payload: dict) -> dict:
    """Plugin hooks run in every repository where the plugin is enabled: rails apply only where `.adlc/` exists."""
    cwd = _rails_cwd(_cwd_from(payload))
    if mode == "shell" and workspace.module_top(cwd) is not None:
        stopped = hard_stop(_command_from(payload))
        if stopped is not None:
            return _permission(stopped)
    if workspace.disabled():
        return {"additional_context": ""} if mode == "session" else {"permission": "allow"}
    active = workspace.module_top(cwd) is not None
    if mode == "session":
        text = session.context(cwd) or ""
        if active:
            text += " " + PLUGIN_RAILS.format(tasks=workspace.tasks_root(cwd))
            now = version.current()
            text += f" ADLC Framework {now}."
            stale = version.stale_install()           # I119: say so at the start, not on the first command
            version.register()
            version.rules_changed(str(payload.get("session_id") or ""))   # I131: this session's view of the rules
            if stale:
                text += " " + stale + "."
            manifest, why = workspace.active_manifest(cwd=cwd)
            if manifest:
                text += f" Active task: {manifest} (chosen by {why}; switch with `adlc task activate --id <id>`)."
                brief = session.task_brief(manifest)
                if brief:
                    text += " " + brief
                try:
                    started = json.loads(manifest.read_text(encoding="utf-8")).get("adlc_version")
                except (OSError, ValueError):
                    started = None
                if started and started != now:
                    from .workspace import CORE
                    # I66/I71: name the running copy's files; a resumed session still holds the old prompt in context
                    text += (f" That task started on ADLC Framework {started}: re-read {(CORE / 'core' / 'operating-prompt.md').as_posix()}"
                             f" (it replaces the one read earlier in this session) and read "
                             f"{(CORE / 'CHANGELOG.md').as_posix()} ({started} -> {now}), then tell the user if a "
                             "change affects the task.")
            else:
                text += " ADLC Framework enabled but not loaded in this session: no active task."
            note = session.mid_change_note(cwd)                       # I161
            if note:
                text += " " + note
        return {"additional_context": text.strip()}
    if not active:
        return {"permission": "allow"}
    return handle(mode, payload, cwd=cwd)


def _after_commit(manifest_path: str, command: str) -> str:
    """After `git commit` in COMMIT_PR, dco and branch_scope read the new commit at once: leaving COMMIT_PR needs them at
    its HEAD, and nothing else has to be re-checked. Never fails the hook; the transition still checks."""
    from .guard import classify_shell
    if classify_shell(command) != "commit":
        return ""
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        if doc.get("current_state") != "COMMIT_PR":
            return ""
        from . import gates
        res = gates.refresh(manifest_path, "COMMIT_PR")
    except Exception as e:
        return f"ADLC Framework: dco and branch_scope were not refreshed after the commit ({type(e).__name__}: {e})."
    rows = [f.message for f in res.findings if f.rule_id in ("GAT-001", "GAT-002", "GAT-005", "GAT-006")]
    return f"ADLC Framework checked the new commit: {'; '.join(rows)}." if rows else ""


def _learn_news(manifest_path: str) -> str:
    """The person's new questions on the Learn board, for the session itself: a subagent has its own job."""
    if os.environ.get("ADLC_SUBAGENT") == "1":
        return ""
    try:
        from . import learn
        return learn.news(manifest_path)
    except Exception:  # a question must never break the hook; the next state move reminds again (LSN-004)
        return ""


def handle(mode: str, payload: dict, cwd: str | None = None) -> dict:
    manifest = str(find_active_manifest(cwd=cwd) or "") or None
    if mode == "session":
        extra = SESSION_CONTEXT
        if manifest:
            extra += f" Active task: {manifest}."
        return {"additional_context": extra}
    if mode == "ask":
        if manifest:
            from . import usage
            usage.mark(manifest, "wait: AskUserQuestion")
        return {"permission": "allow"}
    if mode == "usage":
        if not manifest:
            return {"permission": "allow"}
        from . import usage
        tool = str(payload.get("tool_name") or "")
        if tool == "Task":
            tool = "Agent"
        event = str(payload.get("hook_event_name") or "")
        if event in ("SubagentStop", "subagentStop"):
            # B108: stopping is the remedy for a subagent over its budget. Refusing the stop made it take another
            # turn per refusal (1.27M -> 1.30M weighted in seconds on MOSIP-45835) and it could never end.
            return {"permission": "allow"}
        return _permission(usage.hook_check(manifest, tool, event, _agent_target(payload)))
    if mode == "post":
        if not manifest:
            return {"permission": "allow"}
        from .guard import post_shell
        changed = version.RULES_CHANGED if version.rules_changed(str(payload.get("session_id") or "")) else ""
        res = post_shell(manifest, _cwd_from(payload))
        pushed = _after_commit(manifest, _command_from(payload))
        if pushed:
            changed = (pushed + " " + changed).strip()
        changed = (changed + " " + _learn_news(manifest)).strip()
        blocking = [f for f in res.findings if f.severity == BLOCK and not f.approved_by]
        if not blocking and res.status != "NOT_RUN":
            return {"additional_context": changed} if changed else {"permission": "allow"}
        msg = "ADLC Framework guard: " + "; ".join(f"{f.rule_id}: {f.message}" for f in blocking)
        return {"additional_context": (msg + " " + changed).strip(), "user_message": msg}
    if mode == "precompact":
        if manifest:
            from . import handover
            handover.run(manifest, quick=True)                   # B220: within the hook's time limit
            brief = session.task_brief(Path(manifest))
        else:
            brief = ""
        msg = ("ADLC Framework resume written before compact. " + brief).strip()
        return {"user_message": msg, "additional_context": msg}
    if mode == "shell":
        command = _command_from(payload)
        out = _permission(check_shell(command, manifest))
        if out.get("permission") == "allow":
            decision = person_decision(command)
            if decision:
                return _decision_prompt(payload, command, decision)
        return out
    if mode == "write":
        return _permission(check_write(_path_from(payload), manifest, _cwd_from(payload)))
    if mode == "read":
        return _permission(check_read(_path_from(payload), _cwd_from(payload), manifest))
    return {"permission": "allow"}


def _git_commit_command(msg_file: str | None, final: bool = False) -> str:
    """The commit as a command. Only commit-msg (`final`) has the message being committed; at pre-commit the file
    still holds the previous one, so its subject is not judged."""
    signed, subject = True, ""
    if msg_file:
        p = Path(msg_file)
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace")
            signed = "signed-off-by:" in text.lower()
            subject = next((x.strip() for x in text.splitlines() if x.strip()), "")
    if not signed:
        return "git commit -m unsigned"
    return "git commit -s -m '" + re.sub(r"""['"`$\\]""", " ", subject) + "'" if final else "git commit -s --no-edit"


def git_exit(mode: str, argv: list[str]) -> int:
    manifest = str(find_active_manifest() or "") or None
    if mode == "git-commit":
        msg = argv[0] if argv else None
        if not msg:
            git_dir = Path(".git")
            cand = git_dir / "COMMIT_EDITMSG"
            msg = str(cand) if cand.is_file() else None
        res = check_shell(_git_commit_command(msg, final=bool(argv)), manifest)
    elif mode == "git-push":
        res = check_shell("git push origin HEAD", manifest)
    else:
        return 0
    blocking = [f for f in res.findings if f.severity == BLOCK and not f.approved_by]
    if blocking or res.status in ("FAIL", "NOT_RUN"):
        lines = [f"{f.rule_id}: {f.message}" for f in blocking] or [res.summary]
        sys.stderr.write("ADLC Framework guard: " + "; ".join(lines) + "\n")
        return 1
    return 0


def detect_protocol(payload: dict, flag_claude: bool, flag_cursor: bool = False) -> str:
    if flag_cursor:                                # Cursor payloads also carry hook_event_name
        return "cursor"
    if flag_claude:
        return "claude"
    if payload.get("hook_event_name") or payload.get("tool_name"):
        return "claude"
    return "cursor"


def detect_mode(payload: dict) -> str:
    event = str(payload.get("hook_event_name") or "")
    if event in ("SessionStart", "sessionStart"):
        return "session"
    if event in ("PreCompact", "preCompact"):
        return "precompact"
    if event in ("SubagentStop", "subagentStop"):
        return "usage"
    tool = str(payload.get("tool_name") or "")
    if event in ("PostToolUse", "postToolUse") and tool in ("Bash", "PowerShell", "Shell"):
        return "post"
    if tool in ("Agent", "SendMessage", "Task"):
        return "usage"
    if tool in ("Write", "Edit", "StrReplace"):
        return "write"
    if tool == "Read":
        return "read"
    if tool == "AskUserQuestion":
        return "ask"
    if tool == "Bash" or _command_from(payload):
        return "shell"
    if payload.get("tool_input") or payload.get("path"):
        return "write"
    return "session"


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    flag_claude = "--claude" in args
    if flag_claude:
        args.remove("--claude")
    plugin = "--plugin" in args
    if plugin:
        args.remove("--plugin")
    flag_cursor = "--cursor" in args
    if flag_cursor:
        args.remove("--cursor")
    mode = args[0] if args else "auto"
    rest = args[1:]
    if mode in ("git-commit", "git-push"):
        return git_exit(mode, rest)

    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    protocol = detect_protocol(payload, flag_claude, flag_cursor)
    # The mark is for this hook process only. Restore whatever the caller had so a later command in the same
    # interpreter (the test runner) is not treated as a subagent.
    previous_mark = os.environ.get("ADLC_SUBAGENT")
    try:
        return _dispatch(mode, payload, protocol, plugin)
    finally:
        if previous_mark is None:
            os.environ.pop("ADLC_SUBAGENT", None)
        else:
            os.environ["ADLC_SUBAGENT"] = previous_mark


def _dispatch(mode: str, payload: dict, protocol: str, plugin: bool) -> int:
    _mark_subagent(payload)
    if mode == "auto":
        mode = detect_mode(payload)
    out = handle_plugin(mode, payload) if plugin else handle(mode, payload)
    if mode == "shell":
        out = mark_subagent_command(payload, out)
    if out.get("additional_context") == "":
        return 0                                   # nothing to say: print nothing
    if protocol == "cursor" and plugin and out.get("additional_context") and "ACTIVE" in out["additional_context"]:
        out["additional_context"] = (out["additional_context"]
            .replace("use the adlc skill workflow", "use the ADLC Framework workflow (`python .cursor/adlc.py rule`)")
            .replace("in .claude/settings.local.json (\"enabledPlugins\": {\"adlc@mosip-labs\": false})",
                     "in .cursor/adlc.local.json ({\"enabled\": false})")
            .replace("`adlc task new`", "`python .cursor/adlc.py task new`")
            .replace("`adlc manifest ", "`python .cursor/adlc.py manifest "))
        out["additional_context"] += (" Cursor: run `python .cursor/adlc.py rule` before the first change and follow it; "
                                     "validators run as `python .cursor/adlc.py <command>`.")
    event = str(payload.get("hook_event_name") or ("SessionStart" if mode == "session" else "PreToolUse"))
    if protocol == "claude" and event in ("PreCompact", "preCompact"):
        # Claude Code uses a PreCompact hook's plain stdout as instructions for the compaction summary
        text = out.get("additional_context") or out.get("user_message") or ""
        if text:
            sys.stdout.write(text + "\n")
        return 0
    if protocol == "claude":
        out = to_claude(out, event)
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0
