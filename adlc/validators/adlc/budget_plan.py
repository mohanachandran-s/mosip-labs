"""I158: size a task's budget once, with its plan, from what earlier tasks in the workspace really used.

Every service consolidation and the review fixes after it stopped mid-task on a per-state budget (IMPLEMENTATION 3.76M
against 1M on ARCH-REVIEW-FIXES, after its full suite had passed), and the person was asked again to raise it. The plan
already knew the size of the work. `adlc budget estimate [--like <task>]... [--scale F]` reads the usage.json of earlier tasks of the same type (or
the ones named) (written by `adlc gates
refresh`), takes for every state still ahead on this task's path the highest budgeted use seen there plus a margin,
and prints the lines the person approves with the plan, in the same `approval batch` file:

  adlc budget set --id <task> --hot-state IMPLEMENTATION=4500000 ... --approver <person> --reason <why>
  adlc approval add --id <task> --for gate_exception --exception --gate token_budget --budget-limit <N> ...

A cap is only ever raised above the task's own (core/usage-budget.yaml, task type, risk tier); a state with no history
keeps its default. USE-004 / USE-003 still stop the task beyond what the person approved.

  BUD-001  the estimate (per state, the task total, and the lines to approve)                      INFO
  BUD-002  no earlier task in this workspace has a usage.json: the defaults stand                  WARN

I177: with three or more finished subagent runs on those tasks, per_subagent is sized too (75th percentile x margin).
"""
from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

from . import manifest
from .result import INFO, WARN, Result
from .usage import WAIT_STATES, load_budget

MARGIN = 1.25
STEP = 500_000
SKIP = {"S0_BOOTSTRAP_CHECK", "INTAKE", "DONE"} | WAIT_STATES


def _up(n: float) -> int:
    return int(math.ceil(n / STEP) * STEP)


def _task_type(task_dir: Path) -> str:
    try:
        return json.loads((task_dir / "task-manifest.json").read_text(encoding="utf-8")).get("task_type") or ""
    except (OSError, ValueError):
        return ""


def history(tasks_dir: Path, own: Path, task_type: str = "", like: list[str] | None = None,
            scale: float = 1.0) -> tuple[dict[str, list[int]], list[str]]:
    """Budgeted use per state on comparable tasks of this workspace: the ones named in `like`, else those of the same
    task type (a service consolidation's 95M implementation says nothing about a three-comment refactor). `scale`
    shrinks or grows them when this plan is smaller or larger."""
    seen: dict[str, list[int]] = {}
    used: list[str] = []
    for f in sorted(tasks_dir.glob("*/usage.json")):
        if f.parent.resolve() == own:
            continue
        name = f.parent.name
        if like and name not in like:
            continue
        if not like and _task_type(f.parent) != task_type:
            continue
        try:
            stages = json.loads(f.read_text(encoding="utf-8")).get("by_stage") or {}
        except (OSError, ValueError):
            continue
        used.append(name)
        for state, b in stages.items():
            n = int(int((b or {}).get("budgeted") or 0) * scale)
            if n > 0:
                seen.setdefault(state, []).append(n)
    return seen, used


def agent_runs(tasks_dir: Path, own: Path, names: list[str], scale: float = 1.0,
               role: str = "software-developer") -> list[int]:
    """I177: what one subagent run really used on the comparable tasks (finished agents, not the main session)."""
    out = []
    for name in names:
        try:
            agents = json.loads((tasks_dir / name / "usage.json").read_text(encoding="utf-8")).get("by_agent") or {}
        except (OSError, ValueError):
            continue
        for who, b in agents.items():
            n = int(int((b or {}).get("budgeted") or 0) * scale)
            kind = str((b or {}).get("agent_type") or "")
            if who != "main" and n > 0 and (not role or not kind or role in kind):
                out.append(n)
    return out


def spent(task_dir: Path) -> int:
    try:
        return int((json.loads((task_dir / "usage.json").read_text(encoding="utf-8")).get("overall") or {})
                   .get("budgeted") or 0)
    except (OSError, ValueError):
        return 0


def estimate(path: str, like: list[str] | None = None, scale: float = 1.0) -> Result:
    res = Result("budget-estimate", inputs={"manifest": path, "like": like or [], "scale": scale})
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    task_dir = Path(path).resolve().parent
    tid = doc.get("task_id") or task_dir.name
    tpl = manifest.load_template(doc.get("task_type")) or {}
    order = [s for s in tpl.get("path", []) if s not in SKIP]
    cur = doc.get("current_state")
    ahead = order[order.index(cur):] if cur in order else order
    budget = load_budget(doc)
    if scale <= 0:
        res.add("BUD-002", WARN, "--scale is a positive factor, e.g. 0.2 when this plan is a fifth of the size")
        return res.finish()
    seen, used_tasks = history(task_dir.parent, task_dir, doc.get("task_type") or "", like, scale)
    if not seen:
        res.add("BUD-002", WARN, ("none of " + ", ".join(like) if like else
                                  f"no earlier {doc.get('task_type')} task") + " in this workspace has a usage.json "
                "(`adlc gates refresh` writes it): the defaults stand",
                remediation="name comparable tasks: adlc budget estimate --like <task> [--scale <factor>]")
        return res.finish()
    raise_to, rows, need = {}, [], 0
    for state in ahead:
        cap = int(budget["hot_states"].get(state, budget["per_state"]))
        runs = seen.get(state) or []
        if not runs:
            rows.append(f"{state} cap {cap:,} (no history)")
            need += cap // 2
            continue
        typical, top = statistics.median(runs), max(runs)
        want = _up(top * MARGIN)
        need += int(typical)
        if want > cap:
            raise_to[state] = want
        rows.append(f"{state} typical {typical:,.0f}, highest {top:,} over {len(runs)} task(s): cap "
                    + (f"{cap:,} -> {want:,}" if want > cap else f"{cap:,} kept"))
    used = spent(task_dir)
    total = _up((used + need) * MARGIN)
    # I177: every batch agent of a review round ran 2-6x over per_subagent (2.4M, 1.2M, 3.0M against 500k), so the cap
    # only stopped them late. Size it with the plan from the agents of the same comparable tasks.
    runs = sorted(agent_runs(task_dir.parent, task_dir, used_tasks, scale))
    sub = 0
    if len(runs) >= 3:
        p75 = runs[min(len(runs) - 1, int(math.ceil(len(runs) * 0.75)) - 1)]
        sub = _up(p75 * MARGIN)
        rows.append(f"one subagent: typical {statistics.median(runs):,.0f}, 75th percentile {p75:,} over {len(runs)} "
                    f"run(s): per_subagent " + (f"{budget['per_subagent']:,} -> {sub:,}" if sub > budget["per_subagent"]
                                               else f"{budget['per_subagent']:,} kept"))
    lines = []
    flags = " ".join(f"--hot-state {s}={n}" for s, n in raise_to.items())
    if sub > budget["per_subagent"]:
        flags = (flags + f" --per-subagent {sub}").strip()
    if flags:
        lines.append(f'adlc budget set --id {tid} ' + flags
                     + ' --approver "<person>" --reason "sized from the plan and earlier tasks (adlc budget estimate)"')
    if total > budget["per_task"]:
        lines.append(f'adlc approval add --id {tid} --for gate_exception --exception --gate token_budget '
                     f'--budget-limit {total} --approver "<person>" --reason "task total sized from the plan and '
                     f'earlier tasks (adlc budget estimate)" --scope "{tid} token_budget" '
                     f'--no-follow-up "budget sized once with the plan"')
    res.add("BUD-001", INFO, f"from {', '.join(used_tasks)}" + (f" x{scale:g}" if scale != 1 else "")
            + f"; {len(ahead)} state(s) ahead; spent {used:,}; expected about {need:,} more; "
            f"task limit {budget['per_task']:,}" + (f" -> {total:,}" if total > budget["per_task"] else " kept")
            + ". " + "; ".join(rows)
            + (". Put these lines in the plan's approval batch file: " + " || ".join(lines) if lines
               else ". The defaults cover it: nothing to approve"))
    res.inputs["lines"] = lines
    return res.finish()
