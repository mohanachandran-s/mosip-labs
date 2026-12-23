"""Token usage per task, per workflow stage and per step, from the agent's own transcript.

  python -m adlc usage --manifest <task-manifest.json> --mark "<step label>"     # start a step (no transcript needed)
  python -m adlc usage --manifest <task-manifest.json> --transcript <session.jsonl> [--transcript ...] [--out usage.json]

The transcript (Claude Code: ~/.claude/projects/<workspace-slug>/<session-id>.jsonl, plus <session-id>/subagents/*.jsonl,
included automatically) records the API usage of every model call. Calls are assigned to the task by time:
  - stage = the workflow state the manifest was in when the call happened (manifest.started_at + state_history)
  - step  = the latest `usage_marks` label at or before the call
Token kinds: input (uncached), cache_write, cache_read, output. `fresh` = input + cache_write + output, the tokens that
were new to the model in that call; cache_read is the re-read conversation, cheap but often the largest number.
Calls are de-duplicated by message id. The numbers are what the API reported, not estimates.

Budgets compare `metric` (core/usage-budget.yaml): `weighted` (default) = fresh + cache_read * cache_read_weight (0.1,
roughly its price), so a long but cheap conversation does not trip the cap; `total` counts every token at full weight.
Waiting on a person is not waste: calls made while the task is in WAITING_FOR_USER, or in a step whose mark starts with
`wait:` (`usage --mark "wait: user installs JDK 25"`), are reported under `waited` and left out of every cap.

With no --transcript and no `usage_transcripts` on the manifest, the Claude Code transcripts are found by themselves:
every <claude config>/projects/<slug>/*.jsonl whose slug is the clone (or one of its .adlc-work worktrees) and that
was written after started_at. `CLAUDE_CONFIG_DIR` overrides ~/.claude.

  USE-001  transcripts were found but no call falls inside the task's time window  BLOCK (the meter is blind)
  USE-002  manifest has no started_at                                 BLOCK (cannot attribute usage)
  USE-003  task total tokens exceed usage-budget.yaml per_task        BLOCK
  USE-004  a workflow state exceeds its per_state / hot_states cap    BLOCK
  USE-005  a state is past warn_ratio of its cap                      WARN
  USE-006  no metered calls (typical on Cursor): adapter fire-break is the control  INFO
  USE-007  a specialist packet on disk exceeds packet_max_chars       BLOCK
  USE-008  a packet looks like a dump of ADLC Framework core / a full report BLOCK
  USE-009  a recorded transition has no usage_mark (Cursor has no transcript; --apply must stamp one) BLOCK
  USE-010  running under Claude Code (CLAUDECODE=1) and no transcript found: the budget cannot stop   BLOCK
  USE-011  one subagent's total exceeds per_subagent (split its batch; brief from the facts packet)  BLOCK
           (WARN once that subagent is finished: an earlier session, or 30 min silent while the session went on)
  USE-012  a call's context exceeded context_warn (orchestrator: /compact or resume in a new session;
           subagent: smaller batch, do not keep SendMessage-ing it)                                  WARN
  USE-013  a transition's recorded peak context is over context_warn: compact before the next stage  WARN
  USE-019  under Claude Code, the main session's current context is over context_warn (context_warn_1m in a 1M-context
           session, I116) at a forward
           transition: the person runs /compact, then the transition is repeated (I58)              BLOCK
  USE-014  hook refuses SendMessage to a subagent over per_subagent or context_warn (a fresh Agent is
           the remedy and is not refused because an older subagent went over)                       BLOCK
  USE-015  task wall clock exceeds wall_min                                                           BLOCK
  USE-016  wall clock is past 80% of the plan session (5h) or the week's task time                    WARN
  (B216: USE-019 lets a move go on within compact_grace, 40,000, of the size right after the last /compact)
  USE-022  a repair after PR_CLOSEOUT (CI or review) spent more than per_repair                        BLOCK

I169: in a review-round task the discussion with the person (every call before the person's `round close`, in the
states before the fixing) is the person's time, counted as waiting, not against per_task.
I171: a repair that re-enters from PR_CLOSEOUT (a failing CI check, a valid comment) has its own allowance,
per_repair (default 3,000,000), counted apart from the finished task's per_task.

Exceeding a budget is WAITING_FOR_USER: continue (attributed exception on token_budget), split the task, or abort.
A recorded `adlc approval add --exception --gate token_budget [--budget-limit <tokens>]` (or a standing approval
naming token_budget) turns USE-003, USE-004, USE-015 and the USE-014 reserve refusal into WARN naming the exception.
With --budget-limit, spend past that new ceiling blocks again. Without one, the exception covers the spend at the
time it was recorded (`budget_spent`) plus one more per_task, or twice per_task for an older record that has no
`budget_spent`; past that USE-003 blocks again and the person decides once more (I58). Per-subagent hygiene (USE-011 for a running subagent,
USE-014 for SendMessage to one over its cap) stays BLOCK: the fix is a fresh subagent with a packet, not more budget.
A finished subagent's overrun cannot be undone, so it is reported as history (USE-011 WARN).
"""
from __future__ import annotations

import bisect
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .exceptions import live as exception_live
from .result import BLOCK, INFO, WARN, Result

CORE = Path(__file__).resolve().parents[2]
BUDGET_FILE = CORE / "core" / "usage-budget.yaml"
DUMP_RX = re.compile(
    r"Carried over from the SDET Architect|core/workflow\.yaml|quality-gates\.yaml"
    r"|BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY"
    r"|surefire-reports|ExtentHtmlReporter|full-report",
    re.I,
)

KINDS = ("input", "cache_write", "cache_read", "output")


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def mark(manifest_path: str, label: str) -> Result:
    p = Path(manifest_path)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc.setdefault("usage_marks", []).append({"label": label, "at": now_iso(), "state": doc.get("current_state")})
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    from .manifest import stamp_manifest
    stamp_manifest(manifest_path)
    res = Result("usage-mark", inputs={"label": label, "state": doc.get("current_state")})
    res.summary = f"step '{label}' started in {doc.get('current_state')}"
    return res.finish()


def calls(transcripts: list[str]) -> list[dict]:
    """[{at, model, input, cache_write, cache_read, output}] de-duplicated by message id, sorted by time."""
    files: list[Path] = []
    for t in transcripts:
        p = Path(t)
        files.append(p)
        sub = p.with_suffix("") / "subagents"
        if sub.is_dir():
            files += sorted(sub.glob("*.jsonl"))
    seen: dict[str, dict] = {}
    for f in files:
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                msg = d.get("message") if isinstance(d.get("message"), dict) else None
                u = (msg or {}).get("usage")
                if not u or not d.get("timestamp"):
                    continue
                key = msg.get("id") or f"{f.name}:{d.get('uuid')}"
                session = f.parent.parent.name if f.parent.name == "subagents" else f.stem
                seen[key] = {"at": _ts(d["timestamp"]), "model": msg.get("model", ""), "subagent": f.parent.name == "subagents",
                             "source": f.stem if f.parent.name == "subagents" else "main", "session": session,
                             "input": u.get("input_tokens", 0) or 0, "cache_write": u.get("cache_creation_input_tokens", 0) or 0,
                             "cache_read": u.get("cache_read_input_tokens", 0) or 0, "output": u.get("output_tokens", 0) or 0}
    return sorted(seen.values(), key=lambda c: c["at"])


def _slug(path: Path) -> str:
    """Claude Code's project folder name: every non-alphanumeric character of the absolute path becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def discover(manifest_path: str, started_at: str) -> list[str]:
    """Claude Code transcripts of sessions run in the task's clone or its worktrees since the task started."""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    m = Path(manifest_path).resolve()
    # <clone>/.adlc-work/tasks/<id>/task-manifest.json -> <clone>
    clone = m.parents[3] if len(m.parents) > 3 and m.parents[2].name == ".adlc-work" else None
    if clone is None or not root.is_dir():
        return []
    prefix = _slug(clone).lower()
    since = _ts(started_at) - 60
    out: list[str] = []
    for d in root.iterdir():
        name = d.name.lower()
        if not d.is_dir() or not (name == prefix or name.startswith(prefix + "--adlc-work-")):
            continue
        for f in d.glob("*.jsonl"):
            try:
                if f.stat().st_mtime >= since:
                    out.append(str(f))
            except OSError:
                continue
    return sorted(out)


def _tier(raw: dict, doc: dict) -> dict:
    """Task type, then risk tier, then the manifest's own budget. Higher layers replace named caps, except that the risk
    tier never lowers a number the task type raised (I127: service-consolidation's 24M per_task over L3's 12M)."""
    merged = dict(raw)
    typed: dict = {}
    for table, key in (("by_task_type", doc.get("task_type") or ""), ("by_risk", doc.get("risk_tier") or "")):
        extra = (raw.get(table) or {}).get(key) or {}
        if not isinstance(extra, dict):
            continue
        for name, val in extra.items():
            if table == "by_risk" and isinstance(typed.get(name), (int, float)) and isinstance(val, (int, float)):
                val = max(val, typed[name])
            merged[name] = val
        if table == "by_task_type":
            typed = extra
    return merged


def load_budget(doc: dict) -> dict:
    raw = _tier(yaml.safe_load(BUDGET_FILE.read_text(encoding="utf-8")), doc)
    over = (doc.get("usage") or {}).get("budget") or {}
    hot = dict(raw.get("hot_states") or {})
    if over.get("hot_states"):
        hot.update(over["hot_states"])
    elif "per_state" in over:
        hot = {}
    return {
        "per_task": int(over.get("per_task", raw["per_task"])),
        "per_state": int(over.get("per_state", raw["per_state"])),
        "warn_ratio": float(over.get("warn_ratio", raw.get("warn_ratio", 0.7))),
        "hot_states": hot,
        "packet_max_chars": int(over.get("packet_max_chars", raw.get("packet_max_chars", 20000))),
        "per_subagent": int(over.get("per_subagent", raw.get("per_subagent", 1500000))),
        "per_repair": int(over.get("per_repair", raw.get("per_repair", 3000000))),
        "context_warn": int(over.get("context_warn", raw.get("context_warn", 150000))),
        "context_warn_1m": int(over.get("context_warn_1m", raw.get("context_warn_1m", 400000))),
        "wall_min": int(over.get("wall_min", raw.get("wall_min", 0)) or 0),
        "plan_session_min": int(over.get("plan_session_min", raw.get("plan_session_min", 300))),
        "plan_weekly_min": int(over.get("plan_weekly_min", raw.get("plan_weekly_min", 2400))),
        "reserve_min": float(over.get("reserve_min", raw.get("reserve_min", 0)) or 0),
        "metric": str(over.get("metric", raw.get("metric", "total"))),
        "cache_read_weight": float(over.get("cache_read_weight", raw.get("cache_read_weight", 0.1))),
    }


WAIT_STATES = {"WAITING_FOR_USER"}


DISCUSSION_STATES = {"INTAKE", "INPUT_VALIDATION", "IMPLEMENTATION_PLAN"}


def _discussion_end(doc: dict) -> float:
    """I169: a review round's discussion runs until the person closes it; before that, calls are the person's time."""
    if (doc.get("task_type") or "") != "review-round":
        return float("-inf")
    rr = doc.get("review_round") or {}
    if not rr.get("comments"):
        return float("-inf")
    at = rr.get("intake_closed_at")
    try:
        return _ts(at) if at else float("inf")
    except (TypeError, ValueError):
        return float("-inf")


def _repair_start(hist: list) -> float:
    """I171: the first move back out of PR_CLOSEOUT into a repair (FAILURE_TRIAGE or IMPLEMENTATION)."""
    for h in hist or []:
        if h.get("from") == "PR_CLOSEOUT" and h.get("to") in ("FAILURE_TRIAGE", "IMPLEMENTATION"):
            try:
                return _ts(h["at"])
            except (KeyError, TypeError, ValueError):
                continue
    return float("inf")


def _agent_types(transcripts: list) -> dict:
    out = {}
    metas = []
    for t in transcripts or []:
        metas.append(Path(t).with_suffix(".meta.json"))
        sub = Path(t).with_suffix("") / "subagents"
        if sub.is_dir():
            metas += sorted(sub.glob("*.meta.json"))
    for meta in metas:
        try:
            kind = json.loads(meta.read_text(encoding="utf-8")).get("agentType")
        except (OSError, ValueError, AttributeError):
            continue
        if kind:
            out[meta.name[:-len(".meta.json")]] = str(kind)
    return out


def _waiting(stage: str, step: str) -> bool:
    return stage in WAIT_STATES or step.lower().startswith("wait:")


def _check_packets(manifest_path: str, budget: dict, res: Result) -> None:
    root = Path(manifest_path).resolve().parent / "packets"
    if not root.is_dir():
        return
    cap = budget["packet_max_chars"]
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = f.relative_to(root).as_posix()
        if len(text) > cap:
            # I90: FACTS.md is the running fact sheet every brief reads, not a packet built from the repo
            fix = ("condense it: keep the file:line facts the remaining batches need, drop facts of finished batches "
                   "(decisions stay in the manifest)") if f.name == "FACTS.md" else "send ACs + FAIL findings, not the repo"
            res.add("USE-007", BLOCK, f"packet {rel} is {len(text)} chars (max {cap}): {fix}", path=rel,
                    remediation="or the person raises the cap: adlc budget set --packet-max-chars <n> --approver "
                                "<name> --reason <why>")
        if DUMP_RX.search(text) or (len(text) > 8000 and "principles.md" in text):
            res.add("USE-008", BLOCK, f"packet {rel} looks like a core/report dump, not a specialist packet", path=rel)


def _bucket() -> dict:
    return {"calls": 0, **{k: 0 for k in KINDS}, "fresh": 0, "total": 0, "weighted": 0, "budgeted": 0, "waited": 0}


def _add(b: dict, c: dict, weight: float = 0.1, metric: str = "total", waiting: bool = False) -> None:
    b["calls"] += 1
    for k in KINDS:
        b[k] += c[k]
    fresh = c["input"] + c["cache_write"] + c["output"]
    b["fresh"] += fresh
    b["total"] += sum(c[k] for k in KINDS)
    w = int(round(fresh + c["cache_read"] * weight))
    b["weighted"] += w
    spent = w if metric == "weighted" else sum(c[k] for k in KINDS)
    b["waited" if waiting else "budgeted"] += spent


FINISHED_GAP_S = 30 * 60   # a subagent silent this long while the session went on has handed back


HANDBACK = re.compile(r'(?:<task-id>([0-9a-f]{8,})</task-id>(?:(?!<task-id>).)*?<status>(?:completed|failed|killed|stopped)'
                      r'</status>|agent-message from=\\?"([0-9a-f]{8,})\\?">\s*(?:\\n)?\[Subagent hand-back\])', re.S)


def handed_back(transcripts: list[str]) -> dict[str, float]:
    """agent-<id> -> when the main session last got its hand-back or a completed/failed/stopped task notice (B153)."""
    out: dict[str, float] = {}
    for t in transcripts:
        try:
            fh = Path(t).open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if "<task-id>" not in line and "Subagent hand-back" not in line:
                    continue
                at = re.search(r'"timestamp":"([^"]+)"', line)
                for m in HANDBACK.finditer(line):
                    key = "agent-" + (m.group(1) or m.group(2))
                    when = _ts(at.group(1)) if at else 0.0
                    out[key] = max(out.get(key, 0.0), when)
    return out


def _finished(src: str, last_at: dict[str, float], last_session: dict[str, str],
              back: dict[str, float] | None = None) -> bool:
    """A subagent is finished when it handed back and made no call since, ran in an earlier session, or the session
    went on for FINISHED_GAP_S without it.

    Its overrun is then history: no fresh subagent can undo spend that was already made (USE-011 WARN, not BLOCK).
    """
    if src == "main" or src not in last_at:
        return False
    if back and src in back and last_at[src] <= back[src] + 1:      # resumed by SendMessage: calls come after it
        return True
    latest = max(last_at.values())
    main_session = last_session.get("main", "")
    if main_session and last_session.get(src) and last_session[src] != main_session:
        return True
    return latest - last_at[src] > FINISHED_GAP_S


def _transcript_files(transcripts: list[str]) -> list[Path]:
    """Session files plus their subagent transcripts, each path once."""
    files: list[Path] = []
    seen: set[str] = set()
    for item in transcripts:
        p = Path(item)
        candidates = [p]
        sub = p.with_suffix("") / "subagents"
        if sub.is_dir():
            candidates += sorted(sub.glob("*.jsonl"))
        for candidate in candidates:
            try:
                key = str(candidate.resolve())
            except OSError:
                key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            files.append(candidate)
    return files


def habit_counts(transcripts: list[str], start: float | None = None, end: float | None = None) -> dict[str, int]:
    """Whole-file reads and shell writes in the same window as the token totals. A warning, not a gate.

    A Read with offset or limit is a slice. A heredoc is not a write. Conversation text is not a command.
    """
    reads = writes = 0
    write_rx = re.compile(r"(?i)(\bsed\s+-i\b|\bcat\s*>|\btee\b)")
    lo = 0.0 if start is None else start
    hi = float("inf") if end is None else end
    for item in _transcript_files(transcripts):
        try:
            lines = item.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if start is not None or end is not None:
                try:
                    at = _ts(str(event.get("timestamp") or ""))
                except (ValueError, TypeError):
                    continue
                if not lo <= at <= hi:
                    continue
            msg = event.get("message") if isinstance(event.get("message"), dict) else {}
            content = msg.get("content")
            blocks = content if isinstance(content, list) else []
            for block in blocks:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                data = block.get("input") if isinstance(block.get("input"), dict) else {}
                if block.get("name") == "Read" and "offset" not in data and "limit" not in data:
                    reads += 1
                if block.get("name") == "Bash":
                    command = re.sub(r"<<-?\s*['\"]?\w+['\"]?[\s\S]*", "", str(data.get("command") or ""))
                    writes += len(write_rx.findall(command))
    return {"whole_reads": reads, "shell_writes": writes}


def ledger(tasks_root: str) -> Result:
    """Sum usage.json across tasks. Counts and model names only."""
    res = Result("usage-ledger", inputs={"root": tasks_root})
    root = Path(tasks_root)
    rows = []
    weighted = 0
    models: set[str] = set()
    if root.is_dir():
        for path in sorted(root.glob("*/usage.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            spent = int((data.get("overall") or {}).get("weighted") or 0)
            weighted += spent
            models.update(str(m) for m in (data.get("models") or []))
            rows.append({"task_id": data.get("task_id") or path.parent.name, "weighted": spent,
                         "models": data.get("models") or []})
    out = {"tasks": rows, "weighted": weighted, "models": sorted(models)}
    dest = root / "usage-ledger.json"
    try:
        dest.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        return Result.not_run("usage-ledger", f"cannot write {dest}: {exc}")
    res.add("USE-021", INFO, f"{len(rows)} task(s), weighted {weighted:,}; models {', '.join(out['models']) or 'none'}",
            path=str(dest))
    res.inputs["ledger"] = str(dest)
    return res.finish()


def report(manifest_path: str, transcripts: list[str], out: str | None = None) -> Result:
    res = Result("usage", inputs={"manifest": manifest_path, "transcripts": transcripts})
    doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if not doc.get("started_at"):
        res.add("USE-002", BLOCK, "manifest.started_at is missing: set it when the task is created")
        return res.finish()
    # a task can span sessions: transcripts recorded in the manifest are always included
    transcripts = list(dict.fromkeys(doc.get("usage_transcripts", []) + list(transcripts)))
    transcripts = [t for t in transcripts if Path(t).is_file()]
    if not transcripts:
        transcripts = discover(manifest_path, doc["started_at"])
        res.inputs["discovered"] = bool(transcripts)
    res.inputs["transcripts"] = transcripts
    start = _ts(doc["started_at"])
    end = _ts(doc["finished_at"]) if doc.get("finished_at") else float("inf")
    hist = doc.get("state_history", [])
    stage_at = [start] + [_ts(h["at"]) for h in hist]
    stage_name = [doc.get("initial_state") or (hist[0]["from"] if hist else doc.get("current_state"))] + [h["to"] for h in hist]
    marks = sorted(doc.get("usage_marks", []), key=lambda m: m["at"])
    mark_at = [_ts(m["at"]) for m in marks]

    budget = load_budget(doc)
    metric, weight = budget["metric"], budget["cache_read_weight"]
    overall, by_stage, by_step, by_agent, peak, session_peak = _bucket(), {}, {}, {}, {}, {}
    repair = _bucket()
    discussion_end = _discussion_end(doc)                                           # I169
    repair_at = _repair_start(hist)                                                 # I171
    last_at: dict[str, float] = {}
    last_session: dict[str, str] = {}
    last_ctx: dict[str, int] = {}
    seen_models: set[str] = set()
    for c in calls(transcripts):
        if not start <= c["at"] <= end:
            continue
        if c.get("model"):
            seen_models.add(str(c["model"]))
        stage = stage_name[bisect.bisect_right(stage_at, c["at"]) - 1]
        i = bisect.bisect_right(mark_at, c["at"]) - 1
        step = marks[i]["label"] if i >= 0 else "(before first step mark)"
        waiting = _waiting(stage, step) or (c["at"] < discussion_end and stage in DISCUSSION_STATES)
        in_repair = c["at"] >= repair_at
        if in_repair:
            _add(repair, c, weight, metric, waiting)
        _add(overall, c, weight, metric, waiting or in_repair)
        for b in (by_stage.setdefault(stage, _bucket()), by_step.setdefault(step, _bucket()),
                  by_agent.setdefault(c["source"], _bucket())):
            _add(b, c, weight, metric, waiting)
        ctx = c["input"] + c["cache_write"] + c["cache_read"]
        peak[c["source"]] = max(peak.get(c["source"], 0), ctx)
        session_key = (c["source"], c.get("session") or "")
        session_peak[session_key] = max(session_peak.get(session_key, 0), ctx)
        if c["at"] >= last_at.get(c["source"], float("-inf")):
            last_ctx[c["source"]] = ctx
        last_at[c["source"]] = max(c["at"], last_at.get(c["source"], c["at"]))
        last_session[c["source"]] = c.get("session") or ""
    back = handed_back(transcripts)
    kinds = _agent_types(transcripts)                       # I177: per role, so a budget can be sized per role
    for src, b in by_agent.items():
        if src in kinds:
            b["agent_type"] = kinds[src]
        b["peak_context"] = peak.get(src, 0)
        b["last_context"] = last_ctx.get(src, 0)
        b["finished"] = _finished(src, last_at, last_session, back)
    if not overall["calls"]:
        if transcripts:
            res.add("USE-001", BLOCK, f"{len(transcripts)} transcript(s) but no model call inside the task window "
                    "(wrong transcript or started_at?): the budget cannot stop the task")
        elif os.environ.get("CLAUDECODE") == "1":
            res.add("USE-010", BLOCK, "Claude Code session but no transcript found: pass --transcript <session.jsonl> "
                    "(~/.claude/projects/<slug>/<session-id>.jsonl) or record it in usage_transcripts")
        else:
            res.add("USE-006", INFO, "no metered API calls: on Cursor the adapter token fire-break is the control; "
                    "on Claude pass --transcript so the budget can stop the task")
    else:
        for src, b in by_agent.items():
            if src != "main" and b["budgeted"] > budget["per_subagent"]:
                if b["finished"]:
                    # spend already made cannot be undone; USE-014 still refuses SendMessage to this subagent
                    res.add("USE-011", WARN, f"subagent {src}: {b['budgeted']:,} {metric} exceeded per_subagent "
                            f"{budget['per_subagent']:,} (finished: history only; continuing it is refused by USE-014)")
                else:
                    need = int(b["budgeted"] * 1.5) // 100000 * 100000 + 100000
                    tid = doc.get("task_id") or "<task>"
                    res.add("USE-011", BLOCK, f"subagent {src}: {b['budgeted']:,} {metric} exceeds per_subagent "
                            f"{budget['per_subagent']:,} (split its batch; brief it from packets/FACTS.md, not the source tree)",
                            remediation=f"the person decides: let it finish with `adlc budget set --id {tid} "
                                        f"--per-subagent {need} --approver \"<person>\" --reason \"<why>\"`, "
                                        "or stop it and split the rest into smaller agents (I176)")
            if src == "main":
                peaks = [(sid, n) for (who, sid), n in session_peak.items() if who == "main" and n > budget["context_warn"]]
            else:
                peaks = [("", b["peak_context"])] if b["peak_context"] > budget["context_warn"] else []
            for sid, reached in peaks:
                fix = ("/compact or resume in a new session (adlc task resume)" if src == "main"
                       else "smaller batch; start a fresh subagent with a packet instead of SendMessage")
                if src == "main" and b["last_context"] <= budget["context_warn"]:
                    # B160: after /compact the peak is history; asking again for /compact sent the person in a loop
                    fix = f"now {b['last_context']:,} after a compact; no action"
                which = f"main session {sid}" if src == "main" else src
                res.add("USE-012", WARN, f"{which}: context reached {reached:,} "
                        f"(context_warn {budget['context_warn']:,}); every call re-reads it: {fix}")
        if repair["calls"]:
            res.inputs["repair_spent"] = int(repair["budgeted"])
            if repair["budgeted"] > budget["per_repair"]:
                res.add("USE-022", BLOCK, f"repair after PR_CLOSEOUT: {metric} {repair['budgeted']:,} exceeds per_repair "
                        f"{budget['per_repair']:,}", remediation="the person: continue (exception token_budget) or "
                                                               "split the repair into its own task")
        if overall["budgeted"] > budget["per_task"]:
            res.add("USE-003", BLOCK, f"task {metric} {overall['budgeted']:,} exceeds budget {budget['per_task']:,} "
                    "(core/usage-budget.yaml). WAITING_FOR_USER: continue (exception token_budget) / split / abort")
        for stage, b in by_stage.items():
            cap = int(budget["hot_states"].get(stage, budget["per_state"]))
            if stage in WAIT_STATES:
                continue
            if b["budgeted"] > cap:
                res.add("USE-004", BLOCK, f"{stage}: {b['budgeted']:,} {metric} exceeds per-state budget {cap:,} "
                        "(do not re-read core, do not poll, do not paste reports)")
            elif b["budgeted"] > cap * budget["warn_ratio"]:
                res.add("USE-005", WARN, f"{stage}: {b['budgeted']:,} {metric} is past {budget['warn_ratio']:.0%} of budget {cap:,}")
    if seen_models:
        res.add("USE-018", INFO, "models this window: " + ", ".join(sorted(seen_models)))
    _wall(doc, budget, res, manifest_path)
    hist = doc.get("state_history") or []
    marks = doc.get("usage_marks") or []
    if hist and not marks:
        res.add("USE-009", BLOCK, "state_history has hops but no usage_marks: `manifest --apply` stamps one; "
                "on Cursor that is the meter (USE-006)")
    for h in hist:
        label = f"{h.get('from')}->{h.get('to')}"
        hat = _ts(h["at"]) if h.get("at") else 0
        if not any(m.get("label") == label or _ts(m.get("at") or h.get("at") or "") >= hat for m in marks):
            res.add("USE-009", BLOCK, f"no usage_mark for {label}: `manifest --apply` stamps it")
    _check_packets(manifest_path, budget, res)
    habits = habit_counts(transcripts, start, end) if transcripts else {"whole_reads": 0, "shell_writes": 0}
    peak_n = max(peak.values()) if peak else 0
    if transcripts:
        level = WARN if habits["whole_reads"] or habits["shell_writes"] else INFO
        res.add("USE-020", level, f"habit: {habits['whole_reads']} whole-file read(s), "
                f"{habits['shell_writes']} shell write(s), peak context {peak_n:,}")
    data = {"task_id": doc.get("task_id"), "generated_at": now_iso(), "window": [doc["started_at"], doc.get("finished_at")],
            "budget": budget, "models": sorted(seen_models), "habits": habits,
            "overall": overall, "repair": repair, "by_stage": by_stage, "by_step": by_step, "by_agent": by_agent,
            "note": (f"fresh = input + cache_write + output; total adds cache_read (re-read context); weighted = fresh + "
                     f"cache_read x {weight:g}. Budgets use {metric}; budgeted leaves out waited (time waiting on a person).")}
    target = Path(out) if out else Path(manifest_path).with_name("usage.json")
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    md = target.with_suffix(".md")
    md.write_text(to_markdown(data), encoding="utf-8")
    res.inputs.update(overall=overall, report=str(md))
    res.summary = (f"{overall['calls']} calls, fresh {overall['fresh']:,} / weighted {overall['weighted']:,} / "
                   f"total {overall['total']:,} tokens (output {overall['output']:,}; budgeted {metric} "
                   f"{overall['budgeted']:,}, waiting on a person {overall['waited']:,}); {md}")
    for stage, b in by_stage.items():
        res.add("USE-STAGE", INFO, f"{stage}: {b['calls']} calls, fresh {b['fresh']:,}, total {b['total']:,}")
    _accept(res, doc, int(overall.get("budgeted") or 0), per_task=int(budget.get("per_task") or 0))
    return res.finish()


def _minutes_since(stamp: str) -> float:
    try:
        then = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (datetime.now(timezone.utc) - then).total_seconds() / 60


def _span_minutes(doc: dict) -> float:
    """Minutes from started_at to finished_at, or to now when the task is still open."""
    start = str(doc.get("started_at") or "")
    end = str(doc.get("finished_at") or "")
    if start and end:
        try:
            opened = datetime.fromisoformat(start.replace("Z", "+00:00"))
            closed = datetime.fromisoformat(end.replace("Z", "+00:00"))
            return max(0.0, (closed - opened).total_seconds() / 60)
        except ValueError:
            return _minutes_since(start)
    return _minutes_since(start)


def _at(stamp: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when


def _mark_order(mark: dict) -> tuple:
    """Chronological for a real timestamp. A missing or unparseable stamp keeps string order."""
    stamp = str(mark.get("at") or "")
    when = _at(stamp)
    if when is None:
        return (1, stamp)
    return (0, when)


def _working_minutes(doc: dict) -> float:
    """Wall-clock minutes the agent was working. WAITING_FOR_USER and a wait: step are paused."""
    start = _at(str(doc.get("started_at") or ""))
    if start is None:
        return _span_minutes(doc)
    end = _at(str(doc.get("finished_at") or "")) or datetime.now(timezone.utc)
    if end < start:
        end = start
    pauses: list[tuple[datetime, datetime]] = []
    hist = [h for h in (doc.get("state_history") or []) if isinstance(h, dict)]
    state = hist[0].get("from") if hist else doc.get("current_state")
    cursor = start
    for hop in hist:
        nxt = _at(str(hop.get("at") or ""))
        if state == "WAITING_FOR_USER" and nxt is not None:
            pauses.append((cursor, min(nxt, end)))
        if nxt is not None:
            cursor = nxt
        state = hop.get("to")
    if state == "WAITING_FOR_USER":
        pauses.append((cursor, end))
    marks = sorted((m for m in (doc.get("usage_marks") or []) if isinstance(m, dict)),
                   key=_mark_order)
    for i, mark in enumerate(marks):
        if not str(mark.get("label") or "").lower().startswith("wait:"):
            continue
        opened = _at(str(mark.get("at") or ""))
        if opened is None:
            continue
        closed = end
        if i + 1 < len(marks):
            nxt = _at(str(marks[i + 1].get("at") or ""))
            if nxt is not None:
                closed = nxt
        pauses.append((max(opened, start), min(closed, end)))
    spans = sorted((a, b) for a, b in pauses if b > a)
    merged: list[tuple[datetime, datetime]] = []
    for opened, closed in spans:
        if merged and opened <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], closed))
        else:
            merged.append((opened, closed))
    paused = sum((closed - opened).total_seconds() for opened, closed in merged) / 60
    total = max(0.0, (end - start).total_seconds() / 60)
    return max(0.0, total - paused)


def _week_minutes(manifest_path: str) -> float:
    root = Path(manifest_path).resolve().parent.parent
    total = 0.0
    if not root.is_dir():
        return 0.0
    for manifest in root.glob("*/task-manifest.json"):
        try:
            task = json.loads(manifest.read_text(encoding="utf-8"))
            started = task.get("started_at") or ""
        except (OSError, ValueError):
            continue
        if not (0 < _minutes_since(started) < 7 * 24 * 60):
            continue
        total += _span_minutes(task)
    return total


RESERVE = "refuse the call before it starts"
ACCEPTABLE = {"USE-003", "USE-004", "USE-015", "USE-022"}


def budget_exception(doc: dict) -> dict | None:
    """The newest attributed token_budget exception still in force (or a standing approval naming token_budget).

    Returns the record plus `ref`, the id the report cites: `exceptions[<i>] by <approver> at <timestamp>`.
    """
    rows = [(i, e) for i, e in enumerate(doc.get("exceptions") or []) if isinstance(e, dict)
            and e.get("gate") == "token_budget" and not e.get("removed_at") and not e.get("test_ids")
            and not e.get("inherited_from") and exception_live(e, doc)
            and e.get("approver") and e.get("reason") and e.get("timestamp")]
    if rows:
        i, e = rows[-1]
        return {**e, "ref": f"exceptions[{i}] by {e['approver']} at {e['timestamp']}"}
    from .manifest import standing_gates
    if "token_budget" in standing_gates(doc):
        for i, a in reversed(list(enumerate(doc.get("approvals") or []))):
            if a.get("action") == "standing" and "token_budget" in (a.get("gates") or []):
                return {**a, "ref": f"approvals[{i}] (standing) by {a.get('approver')} until {a.get('expires')}"}
    return None


def _limit(exc: dict) -> int | None:
    try:
        value = int(exc.get("budget_limit") or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def exception_ceiling(exc: dict, per_task: int) -> tuple[int | None, str]:
    """The spend a token_budget exception covers, and how that number was reached (I58).

    An explicit --budget-limit wins. Without one, a person said "continue" once: that covers what was spent when they
    said it plus one more per_task, not every token after. An older record with no `budget_spent` gets twice per_task.
    """
    limit = _limit(exc)
    if limit:
        return limit, "its --budget-limit"
    try:
        per_task = int(per_task or 0)
        spent = int(exc.get("budget_spent") or 0)
    except (TypeError, ValueError):
        return None, ""
    if per_task <= 0:
        return None, ""
    if spent > 0:
        return spent + per_task, f"{spent:,} spent when it was recorded plus one per_task {per_task:,}"
    return 2 * per_task, f"no --budget-limit and no recorded spend: twice per_task {per_task:,}"


def recorded_spend(manifest_path: str) -> int:
    """The task's budgeted spend in the last usage report beside the manifest (0 when there is none)."""
    try:
        data = json.loads(Path(manifest_path).with_name("usage.json").read_text(encoding="utf-8"))
        return int(((data.get("overall") or {}).get("budgeted")) or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def _accept(res: Result, doc: dict, spent: int, reserve: int = 0, per_task: int = 0) -> None:
    """Budget findings a person accepted become WARN naming the exception; past its ceiling they stay BLOCK."""
    exc = budget_exception(doc)
    if not exc:
        return
    limit, basis = exception_ceiling(exc, per_task)
    res.inputs["token_budget_exception"] = exc["ref"]
    for f in res.findings:
        if f.severity != BLOCK:
            continue
        is_reserve = f.rule_id == "USE-014" and f.message.startswith(RESERVE)
        if f.rule_id not in ACCEPTABLE and not is_reserve:
            continue
        need = spent + (reserve if is_reserve else 0)
        if limit and f.rule_id in ("USE-003", "USE-014") and need > limit:
            f.message += f"; past the {limit:,} that token_budget exception {exc['ref']} allowed ({basis})"
            f.remediation = "WAITING_FOR_USER: a new exception with a higher --budget-limit, split the task, or abort"
            continue
        f.severity = WARN
        f.message += f"; accepted by token_budget exception {exc['ref']}" + (f" (up to {limit:,})" if limit else "")


def _reserve(doc: dict, budget: dict, data: dict, res: Result) -> None:
    """Refuse the call before it starts when the remaining budget cannot cover its reserve."""
    overall = data.get("overall") if isinstance(data.get("overall"), dict) else {}
    metric = str(budget.get("metric") or "weighted")
    try:
        if "budgeted" in overall and overall.get("budgeted") is not None:
            spent = int(overall["budgeted"])
        else:
            raw = overall.get(metric)
            if raw is None:
                raw = overall.get("weighted")
            spent = int(0 if raw is None else raw)
        per_task = int(budget.get("per_task") or 0)
        per_sub = int(budget.get("per_subagent") or 0)
    except (TypeError, ValueError):
        return
    rep = data.get("repair") if isinstance(data.get("repair"), dict) else {}
    if rep.get("calls") or _repair_start(doc.get("state_history") or []) != float("inf"):   # I171: in a repair
        try:
            per_task, spent = int(budget.get("per_repair") or 0), int(rep.get("budgeted") or 0)
        except (TypeError, ValueError):
            return
    if per_task and per_sub and spent + per_sub > per_task:
        res.add("USE-014", BLOCK,
                f"{RESERVE}: {spent:,} spent plus a reserve of {per_sub:,} exceeds per_task {per_task:,}",
                remediation="split the task, or a person records a token_budget exception")
    res.inputs["_spent"], res.inputs["_reserve"] = spent, per_sub
    try:
        reserve_min = float(budget.get("reserve_min") or 0)
        wall = int(budget.get("wall_min") or 0)
    except (TypeError, ValueError):
        return
    if wall and reserve_min and _working_minutes(doc) + reserve_min > wall:
        res.add("USE-015", BLOCK,
                f"{RESERVE}: wall clock plus a reserve of {reserve_min:.0f} min exceeds wall_min {wall}",
                remediation="stop, or a person records a token_budget exception")


def _wall(doc: dict, budget: dict, res: Result, manifest_path: str) -> None:
    mins = _span_minutes(doc)
    working = _working_minutes(doc)
    wall = budget.get("wall_min") or 0
    if wall and wall < working <= wall * 4:
        res.add("USE-015", BLOCK, f"task wall clock {working:.0f} min exceeds wall_min {wall}")
    session, weekly = budget.get("plan_session_min") or 0, budget.get("plan_weekly_min") or 0
    if session and 0.8 * session < mins <= session:
        res.add("USE-016", WARN, f"task wall clock {mins:.0f} min is past 80% of the plan's {session} min session; "
                "compact or stop before the 5-hour limit")
    week = _week_minutes(manifest_path)
    if weekly and week > 0.8 * weekly:
        res.add("USE-016", WARN, f"tasks this week have {week:.0f} min of wall clock, past 80% of {weekly} min")


def current_context(manifest_path: str, doc: dict) -> tuple[int, str] | None:
    """The main session's context on its latest call: (tokens, transcript), or None when there is no transcript.

    The newest main transcript of the task's clone is the session running this command; its last call is the
    context the next call re-reads. Only the tail of the file is read.
    """
    paths = [p for p in doc.get("usage_transcripts") or [] if Path(p).is_file()]
    if not paths and doc.get("started_at"):
        try:
            paths = discover(manifest_path, doc["started_at"])
        except (OSError, ValueError):
            paths = []
    files = []
    for p in paths:
        try:
            files.append((Path(p).stat().st_mtime, Path(p)))
        except OSError:
            continue
    if not files:
        return None
    newest = max(files)[1]
    try:
        with newest.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 2_000_000))
            tail = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(tail):
        if '"compact_boundary"' in line:
            # B146: the first tool call after /compact runs before its message (and usage) is written, so the newest
            # usage line was the pre-compact one: MOSIP-45835's push was refused at "152,480" right after a compact.
            try:
                if (json.loads(line) or {}).get("subtype") == "compact_boundary":
                    return 0, str(newest)
            except ValueError:
                pass
            continue
        if '"usage"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        msg = d.get("message") if isinstance(d.get("message"), dict) else None
        u = (msg or {}).get("usage")
        if isinstance(u, dict):
            ctx = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            return ctx, str(newest)
    return None


def compact_required(manifest_path: str, doc: dict) -> str:
    """USE-019: at a forward transition under Claude Code, the main session's live context is over context_warn."""
    if os.environ.get("CLAUDECODE") != "1" or os.environ.get("ADLC_SUBAGENT") == "1":
        return ""
    cur = current_context(manifest_path, doc)
    if not cur:
        return ""
    try:
        cap = int(load_budget(doc).get("context_warn") or 0)
    except (OSError, ValueError, TypeError):
        return ""
    ctx, transcript = cur
    name = "context_warn"
    if cap and ctx > cap and _large_window(transcript):
        cap, name = int(load_budget(doc).get("context_warn_1m") or cap), "context_warn_1m"
    if cap and ctx > cap:
        # B216: the resume and the files re-read after a /compact can sit near the cap; a second /compact two calls
        # later gains nothing. Within compact_grace of the size right after the last compact, the move goes on.
        after = post_compact_size(transcript)
        try:
            grace = int(load_budget(doc).get("compact_grace") or COMPACT_GRACE)
        except (OSError, ValueError, TypeError):
            grace = COMPACT_GRACE
        since = f"; right after the last /compact it was {after:,}" if after else ""
        if after and ctx <= after + grace:
            return ""
        return (f"main session context is {ctx:,} tokens, over {name} {cap:,} ({Path(transcript).name}){since}; "
                "every call re-reads it")
    return ""


COMPACT_GRACE = 40_000


def post_compact_size(transcript: str) -> int:
    """B216: the context of the first call after the newest /compact in the transcript's tail, or 0."""
    try:
        with Path(transcript).open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 4_000_000))
            tail = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    seen = False
    for line in reversed(tail):
        if '"compact_boundary"' in line:
            try:
                if (json.loads(line) or {}).get("subtype") == "compact_boundary":
                    seen = True
                    break
            except ValueError:
                pass
    if not seen:
        return 0
    after = False
    for line in tail:
        if '"compact_boundary"' in line:
            try:
                if (json.loads(line) or {}).get("subtype") == "compact_boundary":
                    after, first = True, 0
                    continue
            except ValueError:
                pass
        if after and '"usage"' in line and not first:
            try:
                u = ((json.loads(line).get("message") or {}).get("usage")) or {}
            except (ValueError, AttributeError):
                continue
            if isinstance(u, dict):
                first = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                         "cache_read_input_tokens"))
    return first if after else 0


SMALL_WINDOW = 200_000


def _large_window(transcript: str) -> bool:
    """I116: the main session has a 1M-token context window. Said by ADLC_CONTEXT_WINDOW, by a `[1m]` model id, or
    shown by a call in the transcript's tail that already held more than a 200k window can."""
    try:
        if int(os.environ.get("ADLC_CONTEXT_WINDOW") or 0) >= 1_000_000:
            return True
    except ValueError:
        pass
    try:
        with Path(transcript).open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 2_000_000))
            tail = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for line in tail:
        if '"usage"' not in line:
            continue
        try:
            msg = (json.loads(line) or {}).get("message")
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        if "[1m]" in str(msg.get("model") or "").lower():
            return True
        u = msg.get("usage")
        if isinstance(u, dict) and sum(int(u.get(k) or 0) for k in
                                       ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")) > SMALL_WINDOW:
            return True
    return False


def compact_hint(manifest_path: str) -> str:
    """USE-013: the last usage report's peak context is over context_warn."""
    path = Path(manifest_path).with_name("usage.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    budget = data.get("budget") or {}
    cap = int(budget.get("context_warn") or 0)
    # B154: only the main session compacts; a subagent's peak is USE-012 (start a fresh one), not a reason to /compact
    main = (data.get("by_agent") or {}).get("main") or {}
    # B160: the context now, not the peak before the last /compact (older reports have no last_context)
    peak = int(main.get("last_context") if main.get("last_context") is not None else main.get("peak_context") or 0)
    if cap and peak > cap:
        return f"USE-013 compact now: main session context {peak:,} exceeds context_warn {cap:,}"
    return ""


def _refresh_from_transcripts(manifest_path: str) -> None:
    """Rewrite usage.json from transcripts when any exist, so a reserve sees completed calls.

    A snapshot with no transcript (the Cursor meter) stays as written.
    """
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    listed = [str(t) for t in (doc.get("usage_transcripts") or []) if Path(str(t)).is_file()]
    found: list[str] = []
    if not listed and doc.get("started_at"):
        try:
            found = discover(manifest_path, str(doc["started_at"]))
        except (OSError, ValueError):
            found = []
    if not listed and not found:
        return
    try:
        report(manifest_path, listed)
    except (OSError, ValueError):
        return


def _names_agent(name: str, target: str) -> bool:
    """`agent-<id>` (transcript stem) against a SendMessage `to` / SubagentStop id, with or without the prefix."""
    t = target.strip()
    return bool(t) and (name == t or name == f"agent-{t}" or name.removeprefix("agent-") == t.removeprefix("agent-"))


def hook_check(manifest_path: str, tool: str = "", event: str = "", target: str = "") -> Result:
    """SubagentStop, Agent/SendMessage, and every Nth hook call. SendMessage over cap is refused.

    Spawning a fresh subagent (Agent/Task) is the remedy for an oversized one, so it is not refused because an older,
    finished subagent went over its cap. SendMessage is checked against its target; with no target named, every
    subagent that is not finished.
    """
    res = Result("usage-hook", inputs={"manifest": manifest_path, "tool": tool, "event": event, "target": target})
    stop = event in ("SubagentStop", "subagentStop")
    watched = tool in ("SendMessage", "Agent", "Task") or stop or event in ("PostToolUse", "postToolUse")
    if not watched and not _tick(manifest_path):
        return res.finish()
    data_path = Path(manifest_path).with_name("usage.json")
    if watched:
        _refresh_from_transcripts(manifest_path)
    if not data_path.is_file():
        try:
            report(manifest_path, [])
        except (OSError, ValueError):
            return Result.not_run("usage-hook", "usage.json could not be written")
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Result.not_run("usage-hook", "usage evidence could not be read")
    budget = data.get("budget") or load_budget(doc)
    if tool in ("SendMessage", "Agent", "Task") and not stop:
        _reserve(doc, budget, data, res)
    if tool == "SendMessage" or stop:
        cap, ctx = int(budget.get("per_subagent") or 0), int(budget.get("context_warn") or 0)
        for name, row in (data.get("by_agent") or {}).items():
            if name == "main":
                continue
            if target and not _names_agent(name, target):
                continue
            if not target and row.get("finished"):
                continue
            spent, peak = int(row.get("budgeted") or 0), int(row.get("peak_context") or 0)
            if (cap and spent > cap) or (ctx and peak > ctx):
                res.add("USE-014", BLOCK, f"refuse {tool or event} for {name}: {spent:,} weighted, context {peak:,} "
                        f"(per_subagent {cap:,}, context_warn {ctx:,}); hand back a progress packet",
                        remediation="start a fresh subagent with the packet; do not SendMessage this one")
    _wall(doc, budget, res, manifest_path)
    spent = int(res.inputs.pop("_spent", 0) or 0) or int(((data.get("overall") or {}).get("budgeted")) or 0)
    _accept(res, doc, spent, int(res.inputs.pop("_reserve", 0) or 0), int(budget.get("per_task") or 0))
    return res.finish()


def _tick(manifest_path: str) -> bool:
    every = int(os.environ.get("ADLC_USAGE_EVERY", "10") or "10")
    counter = Path(manifest_path).with_name(".usage-hook-count")
    try:
        n = int(counter.read_text(encoding="utf-8") or "0") + 1
    except (OSError, ValueError):
        n = 1
    try:
        counter.write_text(str(n), encoding="utf-8")
    except OSError:
        return False
    return every > 0 and n % every == 0


def to_markdown(data: dict) -> str:
    def table(title: str, rows: dict) -> str:
        lines = [f"### {title}", "", "| | calls | input | cache write | cache read | output | fresh | weighted | total "
                 "| waited |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for name, b in rows.items():
            lines.append(f"| {name} | {b['calls']} | {b['input']:,} | {b['cache_write']:,} | {b['cache_read']:,} | "
                         f"{b['output']:,} | {b['fresh']:,} | {b.get('weighted', 0):,} | {b['total']:,} | "
                         f"{b.get('waited', 0):,} |")
        return "\n".join(lines) + "\n"
    return (f"# Token usage - {data['task_id']}\n\nWindow {data['window'][0]} -> {data['window'][1] or 'now'} "
            f"(generated {data['generated_at']}). {data['note']}\n\n"
            + table("Overall", {"task": data["overall"]}) + "\n" + table("By stage", data["by_stage"]) + "\n"
            + table("By step", data["by_step"]) + "\n" + table("By agent (main = orchestrator)", data.get("by_agent", {})))
