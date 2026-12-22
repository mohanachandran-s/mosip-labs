"""Review rounds: a batch of review comments fixed as one small task, not one full pipeline per comment (I154).

A `review-round` task collects every comment of one review (from a PR, an architect, a team lead), sorts each one,
and fixes them together: plan -> code -> unit tests -> one review -> quality gate -> commit on the same PR. Impact
analysis, design, test-case design, the second review and the full regression are not on its path. A comment that
changes the design does not belong in a round: it gets its own refactor or feature task.

  adlc round add     --comment C1 --summary <text> --class local|code|behaviour|design [--source <url|who>] [--file <path>]...
  adlc round close   --approver <person> --reason <why>     the person says the review is complete: the round starts
  adlc round resolve --comment C1 --status fixed|replied --note <commit, or the reply given>
  adlc round plan                                            which steps run, and how long they took on earlier tasks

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


def check_start(doc: dict, res: Result) -> None:
    """Leaving IMPLEMENTATION_PLAN: the round is closed by a person and every comment fits this lane."""
    comments = _comments(doc)
    rr = _round(doc)
    if not comments:
        res.add("RVR-001", BLOCK, "the review round has no comments",
                remediation="adlc round add --comment C1 --summary <comment> --class local|code|behaviour --source <url|who>")
    if not rr.get("intake_closed_by"):
        res.add("RVR-001", BLOCK, "no person closed the round: more comments may still be coming",
                remediation="ask the person; they run: adlc round close --approver <name> --reason <why>")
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
    for c in _comments(doc):
        if c.get("status") not in DONE_STATUSES:
            res.add("RVR-004", BLOCK, f"{c.get('id')}: still {c.get('status') or 'open'}", evidence=str(c.get("id")),
                    remediation=f"adlc round resolve --comment {c.get('id')} --status fixed|replied --note <commit or reply>")


def needs_system_tests(doc: dict) -> bool:
    return any(c.get("class") == "behaviour" for c in _comments(doc))


def add(path: str, cid: str, summary: str, cls: str, source: str = "", files: list[str] | None = None) -> Result:
    from .records import _load, _save_locked, manifest_lock
    res = Result("round-add", inputs={"manifest": path, "id": cid})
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
            rec = {"id": cid, "status": "open", "added_at": _now()}
            items.append(rec)
        rec.update(summary=summary, **{"class": cls})
        if source:
            rec["source"] = source
        if files:
            rec["files"] = sorted(set(rec.get("files") or []) | set(files))
        if cls == "design":
            res.add("RVR-003", WARN, f"{cid} is a design change: it will block this round; give it its own task")
        return _save_locked(path, doc, res, f"{cid} ({cls}) in the round; {len(items)} comment(s)")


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
        rr.update(intake_closed_by=approver, intake_closed_at=_now(), intake_reason=reason)
        return _save_locked(path, doc, res, f"round closed by {approver} with {len(_comments(doc))} comment(s)")


def resolve(path: str, cid: str, status: str, note: str) -> Result:
    from .records import _load, _save_locked, manifest_lock
    res = Result("round-resolve", inputs={"manifest": path, "id": cid})
    if status not in DONE_STATUSES or not note:
        res.add("REC-001", BLOCK, "--status fixed|replied and --note (the commit, or the reply given) are required")
        return res.finish()
    with manifest_lock(path):
        doc = _load(path)
        rec = next((c for c in _comments(doc) if c.get("id") == cid), None)
        if rec is None:
            res.add("REC-001", BLOCK, f"no comment {cid} in this round")
            return res.finish()
        rec.update(status=status, note=note, resolved_at=_now())
        left = [c.get("id") for c in _comments(doc) if c.get("status") not in DONE_STATUSES]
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
    for c in _comments(doc):
        by_cls[str(c.get("class"))] = by_cls.get(str(c.get("class")), 0) + 1
    full = manifest.load_template("refactor").get("path", [])
    skipped = [s for s in full if s not in steps and s not in ("S0_BOOTSTRAP_CHECK", "INTAKE", "DONE")]
    res.add("RVR-007", INFO, f"{len(_comments(doc))} comment(s) "
            f"({', '.join(f'{k} {v}' for k, v in sorted(by_cls.items())) or 'none yet'}); "
            f"steps: {'; '.join(lines)}; typical total ~{total:.0f} min from earlier tasks here; "
            f"not run (a refactor task would): {', '.join(skipped) or 'none'}"
            + ("" if rigs else "; API test rigs only if a comment is classed behaviour"))
    if any(c.get("class") == "design" for c in _comments(doc)):
        res.add("RVR-003", WARN, "a design comment is in the list: it needs its own task before this round can start")
    return res.finish()
