"""Review rounds: a batch of review comments fixed as one small task, not one full pipeline per comment (I154).

A `review-round` task collects every comment of one review (from a PR, an architect, a team lead), sorts each one,
and fixes them together: plan -> code -> unit tests -> one review -> quality gate -> commit on the same PR. Impact
analysis, design, test-case design, the second review and the full regression are not on its path. A comment that
changes the design does not belong in a round: it gets its own refactor or feature task.

  adlc round add     --comment C1 --summary <text> --class local|code|behaviour|design [--source <url|who>] [--file <path>]...
  adlc round agree   --comment C1 --fix <what will change> --why <why> [--summary <the point as agreed>]
                     [--impact <area>]... [--file <path>]...
                                                             the person agreed to this fix in the discussion
  adlc round add     --comment C1 --impact <area> [--file <path>]...      note more impacted areas found while discussing
  adlc round drop    --comment C1 --why <why not>                          the person decided not to fix it
  adlc round defer   --comment C5 --follow-up <task or ticket> --why <the direction agreed>
                                                             agreed, but in its own task (a design point); kept for the handover
  adlc round list                                            the fix list so far: agreed, still under discussion, dropped
  adlc round close   --approver <person> --reason <why>     the person says the discussion is done: the round starts
  adlc round resolve --comment C1 --status fixed|replied --note <commit, or the reply given>
  adlc round plan                                            which steps run, and how long they took on earlier tasks
  adlc round plan --write [--force]                          after the close: draft packets/IMPLEMENTATION_PLAN.md from
                                                             the bound fix list, for the developer to confirm (I170)

Discussion first (I163): each point is talked through with the person one at a time, in any order and as they come:
the agent says what it understood, what it would change and why, the class, and what else it touches: callers,
tests, configuration, docs, and the same pattern in other modules (`--impact`, `--file`), so the fix list names every
place to change. A point the person agrees with goes on
the fix list (`round agree`, with the fix and the reason); one they decide against is dropped (`round drop`). Points
keep being added until the person says the discussion is done. Nothing is fixed before that: `round close`, the
person's, refuses while a point is still under discussion, shows the whole fix list, and binds it (a hash). A point
changed after the close is refused at the start of the fixing (RVR-009); it goes in the next round.

Classes: `local` wording, a comment, a rename inside one file; `code` a code change that keeps what the service does
(move, delete, refactor); `behaviour` changes what the service does, so the API test rigs run (system-tests evidence);
`design` a design change, refused in a round.

  RVR-001  leaving IMPLEMENTATION_PLAN: no comments, or no person closed the round's intake        BLOCK
  RVR-002  a comment with no class or an unknown one                                               BLOCK
  RVR-003  a comment classed design: give it its own refactor or feature task                      BLOCK
  RVR-004  QUALITY_GATE -> COMMIT_PR with a comment still open                                     BLOCK
  RVR-005  `round add` after the intake was closed: start the next round when this one is done     BLOCK
  RVR-006  `round close` by an agent, or with no reason                                            BLOCK
  RVR-007  recorded / the plan preview                                                             INFO
  RVR-008  a point still under discussion (no agree or drop) at the close or the start of fixing  BLOCK
  RVR-009  the fix list changed after the person closed the round                                  BLOCK
  RVR-010  the fix list: each agreed point with its fix and why, then open and dropped points     INFO
  RVR-011  the session is near or over context_warn during the discussion: the points are on disk, ask the person to
           /compact now (at the close it is also the moment, before the plan)                       WARN
"""
from __future__ import annotations

import json
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path

from . import manifest
from .result import BLOCK, INFO, WARN, Result

TASK_TYPE = "review-round"
CLASSES = ("local", "code", "behaviour", "design")
DONE_STATUSES = ("fixed", "replied")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _round(doc: dict) -> dict:
    rr = doc.get("review_round")
    return rr if isinstance(rr, dict) else {}


def _comments(doc: dict) -> list[dict]:
    return [c for c in (_round(doc).get("comments") or []) if isinstance(c, dict)]


def _decision(c: dict) -> str:
    """proposed (still being discussed), agreed (on the fix list), dropped, or deferred (agreed for its own task).
    A comment recorded before I163 has no decision and counts as agreed, as it did then."""
    return str(c.get("decision") or "agreed")


def _to_fix(doc: dict) -> list[dict]:
    return [c for c in _comments(doc) if _decision(c) == "agreed"]


def _list_sha(doc: dict) -> str:
    import hashlib
    rows = sorted((str(c.get("id")), str(c.get("summary_agreed") or c.get("summary") or ""), str(c.get("class") or ""), str(c.get("fix") or ""),
                   str(c.get("why") or ""), tuple(sorted(c.get("files") or [])), tuple(c.get("impacts") or []))
                  for c in _to_fix(doc))
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


def _show(doc: dict, res: Result) -> None:
    for c in _comments(doc):
        d = _decision(c)
        if d == "agreed":                                    # I167: the agreed fix first, the first wording only if no fix
            line = f"fix {c.get('id')} ({c.get('class')}): {c.get('fix') or c.get('summary')}"
            if c.get("fix") and c.get("summary_agreed"):
                line = f"fix {c.get('id')} ({c.get('class')}): {c['summary_agreed']} -> {c['fix']}"
            if c.get("why"):
                line += f" (why: {c['why']})"
            if c.get("impacts"):
                line += "; also: " + "; ".join(c["impacts"])
            if c.get("files"):
                line += "; files: " + ", ".join(c["files"])
        elif d == "dropped":
            line = f"dropped {c.get('id')}: {c.get('summary')} (why not: {c.get('why') or '-'})"
        elif d == "deferred":
            line = (f"own task {c.get('follow_up')} for {c.get('id')}: {c.get('summary')} "
                    f"(direction: {c.get('why') or '-'})")
        else:
            line = f"still under discussion {c.get('id')}: {c.get('summary')}"
        res.add("RVR-010", INFO, line, evidence=str(c.get("id")))


def _undecided(doc: dict) -> list[str]:
    return [str(c.get("id")) for c in _comments(doc) if _decision(c) == "proposed"]


def check_start(doc: dict, res: Result) -> None:
    """Leaving IMPLEMENTATION_PLAN: the round is closed by a person and every comment fits this lane."""
    comments = _to_fix(doc)
    rr = _round(doc)
    if not comments:
        res.add("RVR-001", BLOCK, "the review round has nothing agreed to fix",
                remediation="discuss each point with the person; record it with adlc round add, then adlc round agree "
                            "--comment C1 --fix <what> --why <why> once they agree")
    if not rr.get("intake_closed_by"):
        res.add("RVR-001", BLOCK, "no person closed the round: the discussion may not be done",
                remediation="ask the person; they run: adlc round close --approver <name> --reason <why>")
    left = _undecided(doc)
    if left:
        res.add("RVR-008", BLOCK, f"still under discussion: {', '.join(left)}",
                remediation="finish the discussion: adlc round agree or adlc round drop for each")
    if rr.get("fix_list_sha256") and rr["fix_list_sha256"] != _list_sha(doc):
        res.add("RVR-009", BLOCK, f"the fix list changed after {rr.get('intake_closed_by')} closed the round",
                remediation="put it back as closed; a new point goes in the next round")
    for c in comments:
        cls = c.get("class")
        if cls not in CLASSES:
            res.add("RVR-002", BLOCK, f"{c.get('id')}: class {cls!r} is not one of {', '.join(CLASSES)}",
                    evidence=str(c.get("id")))
        elif cls == "design":
            res.add("RVR-003", BLOCK, f"{c.get('id')}: a design change is not fixed in a review round",
                    evidence=str(c.get("id")),
                    remediation="give it its own refactor or feature task, or re-classify it if the person agrees it "
                                "keeps the design")


def check_done(doc: dict, res: Result) -> None:
    """QUALITY_GATE -> COMMIT_PR: every comment is fixed or answered."""
    for c in _to_fix(doc):
        if c.get("status") not in DONE_STATUSES:
            res.add("RVR-004", BLOCK, f"{c.get('id')}: still {c.get('status') or 'open'}", evidence=str(c.get("id")),
                    remediation=f"adlc round resolve --comment {c.get('id')} --status fixed|replied --note <commit or reply>")


def needs_system_tests(doc: dict) -> bool:
    return any(c.get("class") == "behaviour" for c in _to_fix(doc))


def _note(rec: dict, impacts: list[str] | None, files: list[str] | None) -> None:
    if impacts:
        rec["impacts"] = list(dict.fromkeys((rec.get("impacts") or []) + [i.strip() for i in impacts if i.strip()]))
    if files:
        rec["files"] = sorted(set(rec.get("files") or []) | set(files))


def add(path: str, cid: str, summary: str, cls: str, source: str = "", files: list[str] | None = None,
        impacts: list[str] | None = None) -> Result:
    from .records import _load, _save_locked, manifest_lock
    res = Result("round-add", inputs={"manifest": path, "id": cid})
    if not cls and (impacts or files):                 # I163: more impacted areas for a point already recorded
        with manifest_lock(path):
            doc = _load(path)
            rr = doc.setdefault("review_round", {})
            rec = next((c for c in _comments(doc) if c.get("id") == cid), None)
            if rec is None or rr.get("intake_closed_by"):
                res.add("REC-001" if rec is None else "RVR-005", BLOCK,
                        f"no point {cid}" if rec is None else f"the round was closed by {rr['intake_closed_by']}")
                return res.finish()
            _note(rec, impacts, files)
            return _save_locked(path, doc, res, f"{cid}: {len(rec.get('impacts') or [])} impacted area(s), "
                                                f"{len(rec.get('files') or [])} file(s)")
    if cls not in CLASSES:
        res.add("RVR-002", BLOCK, f"class {cls!r} is not one of {', '.join(CLASSES)}")
        return res.finish()
    with manifest_lock(path):
        doc = _load(path)
        rr = doc.setdefault("review_round", {})
        if rr.get("intake_closed_by"):
            res.add("RVR-005", BLOCK, f"this round was closed by {rr['intake_closed_by']}; {cid} goes in the next round",
                    remediation="finish this round, then: adlc task new --type review-round (one task per review round)")
            return res.finish()
        items = rr.setdefault("comments", [])
        rec = next((c for c in items if c.get("id") == cid), None)
        if rec is None:
            rec = {"id": cid, "status": "open", "decision": "proposed", "added_at": _now()}
            items.append(rec)
        rec.update(summary=summary, **{"class": cls})
        if source:
            rec["source"] = source
        _note(rec, impacts, files)
        if cls == "design":
            res.add("RVR-003", WARN, f"{cid} is a design change: it will block this round; give it its own task")
        return _save_locked(path, doc, res, f"{cid} ({cls}) {_decision(rec)}; {len(items)} point(s)")


def _checkpoint(path: str, doc: dict, res: Result, closing: bool = False) -> None:
    """I168: a long discussion fills the context before the round can move (USE-019 at 197k after 22 points). The
    points are on disk, so the moment to compact is during the discussion or right at the close, not after."""
    try:
        from . import usage
        cur = usage.current_context(path, doc)
        cap = int(usage.load_budget(doc).get("context_warn") or 0)
    except Exception:                                    # no transcript (tests, another client): nothing to say
        cur, cap = None, 0
    ctx = cur[0] if cur else 0
    if cap and ctx > cap * 0.75:
        res.add("RVR-011", WARN, f"session context {ctx:,} tokens (context_warn {cap:,}): the points are saved; ask "
                                 f"the person to /compact now, then `adlc round list` to carry on",
                remediation="stop and ask for /compact; nothing is lost")
    elif closing:
        res.add("RVR-011", INFO, "the fix list is bound and on disk: a good moment to /compact before the plan")


def decide(path: str, cid: str, decision: str, why: str, fix: str = "", impacts: list[str] | None = None,
           files: list[str] | None = None, follow_up: str = "", summary: str = "") -> Result:
    """I163: the outcome of discussing one point with the person: agreed (with the fix and why) or dropped (why not).
    The agent records it as the person said it; the person's `round close` then binds the whole list."""
    from .records import _load, _save_locked, manifest_lock
    verb = {"agreed": "agree", "dropped": "drop", "deferred": "defer"}[decision]
    res = Result(f"round-{verb}", inputs={"manifest": path, "id": cid})
    if decision == "deferred" and not follow_up:
        res.add("REC-001", BLOCK, "defer needs --follow-up <the task or ticket that takes it> and --why <the direction>")
        return res.finish()
    if not why or (decision == "agreed" and not fix):
        res.add("REC-001", BLOCK, "agree needs --fix <what will change> and --why <why>; drop needs --why <why not>")
        return res.finish()
    with manifest_lock(path):
        doc = _load(path)
        rr = doc.setdefault("review_round", {})
        if rr.get("intake_closed_by"):
            res.add("RVR-005", BLOCK, f"this round was closed by {rr['intake_closed_by']}: the fix list is fixed; "
                                      f"{cid} goes in the next round")
            return res.finish()
        rec = next((c for c in _comments(doc) if c.get("id") == cid), None)
        if rec is None:
            res.add("REC-001", BLOCK, f"no point {cid}: adlc round add --comment {cid} ... first")
            return res.finish()
        rec.update(decision=decision, why=why, decided_at=_now())
        if summary:
            rec["summary_agreed"] = " ".join(summary.split())
        _note(rec, impacts, files)
        if decision == "agreed":
            rec["fix"] = fix
        else:
            rec.pop("fix", None)
        if decision == "deferred":
            rec["follow_up"] = follow_up
        else:
            rec.pop("follow_up", None)
        left = _undecided(doc)
        _show(doc, res)
        _checkpoint(path, doc, res)
        return _save_locked(path, doc, res, f"{cid} {decision}; {len(_to_fix(doc))} to fix, "
                                            f"{len(left)} still under discussion")


def show(path: str) -> Result:
    from .records import _load
    res = Result("round-list", inputs={"manifest": path})
    doc = _load(path)
    _show(doc, res)
    if not _comments(doc):
        res.add("RVR-010", INFO, "no points yet")
    return res.finish()


def _repo_head(doc: dict) -> str:
    repos = (doc.get("scope") or {}).get("repositories") or []
    path = repos[0].get("path") if repos else ""
    if not path:
        return ""
    try:
        from .gitio import head
        return head(path) or ""
    except (RuntimeError, OSError):
        return ""


def review_base(doc: dict, path: str) -> str:
    """I180: the commit a review of this task diffs against. A review round fixes points on an existing branch in place,
    so REVIEW-ROUND-2 had no base_commit: its fresh-review packet had no diff stat, and each reviewer chose its own
    base (ARCH-REVIEW-FIXES's fresh-context review read the consolidation: 2.6M tokens for 16 comments). Order: the
    task's base_commit, the repository's baseline, the round's commit at close, then HEAD (a review round fixes
    uncommitted; not the branch's upstream, which on REVIEW-ROUND-2 was the mosip remote's old branch tip and would
    have put the whole consolidation in front of the reviewers again)."""
    entry = next((e for e in (doc.get("scope") or {}).get("repositories") or [] if e.get("path") == path), {})
    base = (doc.get("scope") or {}).get("base_commit") or entry.get("baseline_commit") or entry.get("base_commit") \
        or (doc.get("review_round") or {}).get("base_commit") or ""
    if base or doc.get("task_type") != "review-round" or not path:
        return base
    from .gitio import git
    for ref in ("HEAD",):
        try:
            sha = git(path, "rev-parse", "--verify", "--quiet", ref).strip()
        except (RuntimeError, OSError):
            sha = ""
        if sha:
            return sha
    return ""


def review_scope(doc: dict) -> list[str]:
    """I180: what a reviewer of a review round reads: the round's diff and its agreed points, not the code before it."""
    if doc.get("task_type") != "review-round":
        return []
    out = ["", "Scope (review round): review only this round's diff (the stat below) against the agreed points. For "
           "each point say whether the code does every clause of its agreed fix (file:line), and report new problems "
           "in the changed lines. Code the round did not change is out of scope: a problem there is a note for a "
           "follow-up, not a finding. Do not re-review the earlier task.", "", "Agreed points:"]
    for c in _to_fix(doc):
        fix = " ".join(str(c.get("fix") or "").split())
        out.append(f"- {c.get('id')}: {fix[:400]}")
    return out


def close(path: str, approver: str, reason: str) -> Result:
    from .records import _is_agent, _load, _save_locked, manifest_lock
    res = Result("round-close", inputs={"manifest": path, "approver": approver})
    if not approver or _is_agent(approver) or os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("RVR-006", BLOCK, f"{approver!r}: a person closes the round, from their own terminal")
        return res.finish()
    if not reason:
        res.add("RVR-006", BLOCK, "--reason is required (e.g. 'all comments from the architect review of 12-22')")
        return res.finish()
    with manifest_lock(path):
        doc = _load(path)
        rr = doc.setdefault("review_round", {})
        if not _comments(doc):
            res.add("RVR-001", BLOCK, "the round has no comments to close")
            return res.finish()
        left = _undecided(doc)
        if left:
            _show(doc, res)
            res.add("RVR-008", BLOCK, f"still under discussion: {', '.join(left)}; agree or drop each before the close")
            return res.finish()
        if not _to_fix(doc):
            res.add("RVR-001", BLOCK, "nothing was agreed to fix: no round to run")
            return res.finish()
        rr.update(intake_closed_by=approver, intake_closed_at=_now(), intake_reason=reason,
                  fix_list_sha256=_list_sha(doc))
        base = _repo_head(doc)
        if base:
            rr["base_commit"] = base        # I180: the round's fixes are the diff from here; reviews read only that
        _show(doc, res)
        _checkpoint(path, doc, res, closing=True)
        return _save_locked(path, doc, res, f"round closed by {approver}: {len(_to_fix(doc))} point(s) to fix, "
                                            f"{len(_comments(doc)) - len(_to_fix(doc))} dropped")


def resolve(path: str, cid: str, status: str, note: str) -> Result:
    from .records import _load, _save_locked, manifest_lock
    res = Result("round-resolve", inputs={"manifest": path, "id": cid})
    if status not in DONE_STATUSES or not note:
        res.add("REC-001", BLOCK, "--status fixed|replied and --note (the commit, or the reply given) are required")
        return res.finish()
    with manifest_lock(path):
        doc = _load(path)
        rec = next((c for c in _to_fix(doc) if c.get("id") == cid), None)
        if rec is None:
            res.add("REC-001", BLOCK, f"no agreed point {cid} in this round's fix list")
            return res.finish()
        rec.update(status=status, note=note, resolved_at=_now())
        left = [c.get("id") for c in _to_fix(doc) if c.get("status") not in DONE_STATUSES]
        return _save_locked(path, doc, res, f"{cid} {status}; open: {', '.join(left) or 'none'}")


def _parse(at: str):
    try:
        return datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None


def stage_minutes(tasks_dir: Path) -> dict[str, list[float]]:
    """Minutes spent in each state on the tasks in this folder, from their state_history."""
    out: dict[str, list[float]] = {}
    for f in sorted(tasks_dir.glob("*/task-manifest.json")):
        try:
            hist = json.loads(f.read_text(encoding="utf-8")).get("state_history") or []
        except (OSError, ValueError):
            continue
        for a, b in zip(hist, hist[1:]):
            t0, t1 = _parse(a.get("at")), _parse(b.get("at"))
            if t0 and t1 and a.get("to") == b.get("from") and t1 >= t0:
                out.setdefault(a["to"], []).append((t1 - t0).total_seconds() / 60)
    return out


def plan(path: str) -> Result:
    """Before the round starts: the steps it will run, and their typical minutes on earlier tasks in this folder."""
    from .records import _load
    res = Result("round-plan", inputs={"manifest": path})
    doc = _load(path)
    tpl = manifest.load_template(doc.get("task_type") or TASK_TYPE)
    steps = [s for s in tpl.get("path", []) if s not in ("S0_BOOTSTRAP_CHECK", "INTAKE", "DONE")]
    rigs = needs_system_tests(doc)
    mins = stage_minutes(Path(path).resolve().parent.parent)
    total, lines = 0.0, []
    for s in steps:
        m = mins.get(s)
        typ = statistics.median(m) if m else None
        total += typ or 0
        lines.append(f"{s} ~{typ:.0f} min" if typ is not None else f"{s} (no history)")
    if rigs:
        m = mins.get("SYSTEM_TEST_EXECUTION")
        typ = statistics.median(m) if m else None
        total += typ or 0
        lines.append("API test rigs (a behaviour comment) " + (f"~{typ:.0f} min" if typ is not None else "(no history)"))
    by_cls: dict[str, int] = {}
    for c in _to_fix(doc):
        by_cls[str(c.get("class"))] = by_cls.get(str(c.get("class")), 0) + 1
    full = manifest.load_template("refactor").get("path", [])
    skipped = [s for s in full if s not in steps and s not in ("S0_BOOTSTRAP_CHECK", "INTAKE", "DONE")]
    res.add("RVR-007", INFO, f"{len(_to_fix(doc))} point(s) to fix "
            f"({', '.join(f'{k} {v}' for k, v in sorted(by_cls.items())) or 'none yet'}); "
            f"steps: {'; '.join(lines)}; typical total ~{total:.0f} min from earlier tasks here; "
            f"not run (a refactor task would): {', '.join(skipped) or 'none'}"
            + ("" if rigs else "; API test rigs only if a comment is classed behaviour"))
    if any(c.get("class") == "design" for c in _to_fix(doc)):
        res.add("RVR-003", WARN, "a design comment is in the list: it needs its own task before this round can start")
    return res.finish()


BATCH_ORDER = (("local", "Batch 1: wording, comments, files that leave the PR"),
               ("code", "Batch 2: code that keeps what the service does"),
               ("behaviour", "Batch 3: behaviour changes callers can see"))


def write_plan(path: str, force: bool = False) -> Result:
    """I170: the closed fix list is most of a review round's plan. Draft packets/IMPLEMENTATION_PLAN.md from it, so a
    budget or subagent refusal cannot leave the round without a plan; the developer confirms files and tests."""
    from .records import _load
    res = Result("round-plan-write", inputs={"manifest": path})
    doc = _load(path)
    rr = _round(doc)
    if not rr.get("intake_closed_by"):
        res.add("RVR-001", BLOCK, "the round is not closed: the person closes it before the plan is drafted")
        return res.finish()
    out = Path(path).resolve().parent / "packets" / "IMPLEMENTATION_PLAN.md"
    if out.is_file() and out.stat().st_size and not force:
        res.add("RVR-007", INFO, f"{out} exists; kept (--force to replace it with the draft)")
        return res.finish()
    lines = ["# Implementation plan (draft from the closed fix list: adlc round plan --write)", "",
             f"Round closed by {rr.get('intake_closed_by')} at {rr.get('intake_closed_at')}: {rr.get('intake_reason')}.",
             "The developer confirms each file and the affected test classes before the batch starts.", "",
             "Test cadence: each batch runs only the test classes it touches; the whole suite runs once, after the "
             "last batch" + ("; the API test rigs run once, after that." if needs_system_tests(doc) else "."), ""]
    for cls, title in BATCH_ORDER:
        items = [c for c in _to_fix(doc) if c.get("class") == cls]
        if not items:
            continue
        lines += [f"## {title}", ""]
        for c in items:
            lines.append(f"- **{c.get('id')}**: {c.get('summary_agreed') or c.get('summary')}")
            lines.append(f"  - fix: {c.get('fix') or '-'}")
            if c.get("why"):
                lines.append(f"  - why: {c['why']}")
            for i in c.get("impacts") or []:
                lines.append(f"  - also: {i}")
            if c.get("files"):
                lines.append(f"  - files: {', '.join(c['files'])}")
            lines.append("  - tests: (developer: the affected test classes)")
        lines.append("")
    other = [c for c in _comments(doc) if _decision(c) in ("dropped", "deferred")]
    if other:
        lines += ["## Not in this round", ""]
        lines += [f"- {c.get('id')}: {_decision(c)}" + (f" to {c['follow_up']}" if c.get("follow_up") else "")
                  + f" ({c.get('why') or '-'})" for c in other]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res.add("RVR-007", INFO, f"drafted {out} from {len(_to_fix(doc))} agreed point(s)")
    return res.finish()
