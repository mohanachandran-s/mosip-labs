"""Commands that write task records, so nobody hand-edits the manifest JSON, and `adlc status` to read them.

  REC-001  value refused before anything is written: the enum or schema says what is legal           BLOCK
  REC-002  recorded                                                                                   INFO
  REC-006  an exception on a gate that is never waivable (secrets, requirement_clarity, requirement_fit) BLOCK
  MAN-010  an agent named as approver                                                                 BLOCK
  MAN-011  a reviewer who is an author of the change                                                  BLOCK
  TRI-001  `triage` outside FAILURE_TRIAGE                                                             BLOCK
  TRI-002  `triage` without a hypothesis, or without evidence that exists                              BLOCK

Every write validates the whole manifest against the schema first; a refused write leaves the file as it was.
A record says what a person decided or a reviewer returned. These commands do not decide: run them with what was said.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import manifest
from .result import BLOCK, INFO, WARN, Result

REPAIR_CAP = 3


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_thread_locks: dict[str, threading.RLock] = {}
_thread_locks_guard = threading.Lock()
_lock_depth = threading.local()


def _file_lock(fh) -> None:
    if fh.seek(0, 2) == 0:
        fh.write(b"\0")
        fh.flush()
    fh.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        return
    import fcntl
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)


def _file_unlock(fh) -> None:
    if os.name == "nt":
        import msvcrt
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl
    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextmanager
def manifest_lock(path: str):
    """One task record at a time, across threads and processes, for the whole read and write."""
    key = str(Path(path).resolve())
    with _thread_locks_guard:
        thread_lock = _thread_locks.setdefault(key, threading.RLock())
    with thread_lock:
        depth = getattr(_lock_depth, "n", {})
        n = depth.get(key, 0)
        fh = None
        if n == 0:
            fh = open(key + ".adlc.lock", "a+b")
            _file_lock(fh)
        depth[key] = n + 1
        _lock_depth.n = depth
        try:
            yield
        finally:
            depth[key] = n
            if n == 0 and fh is not None:
                try:
                    _file_unlock(fh)
                finally:
                    fh.close()


def _unbound_exception(doc: dict) -> str:
    from .exceptions import strict_task
    if not strict_task(doc):
        return ""
    rows = [rec for rec in (doc.get("exceptions") or []) if isinstance(rec, dict)]
    rows += [rec for rec in (doc.get("approvals") or [])
             if isinstance(rec, dict) and (rec.get("exception") or rec.get("action") == "gate_exception")]
    for rec in rows:
        if rec.get("removed_at") or rec.get("bound_sha256"):
            continue
        return str(rec.get("gate") or rec.get("action") or "exception")
    return ""


def _save(path: str, doc: dict, res: Result, done: str) -> Result:
    with manifest_lock(path):
        return _save_locked(path, doc, res, done)


def _save_locked(path: str, doc: dict, res: Result, done: str) -> Result:
    import jsonschema
    schema = json.loads(manifest.SCHEMA.read_text(encoding="utf-8"))
    for err in jsonschema.Draft202012Validator(schema).iter_errors(doc):
        res.add("REC-001", BLOCK, f"{'/'.join(map(str, err.path)) or '<root>'}: {err.message}")
    missing = _unbound_exception(doc)
    if missing:
        res.add("REC-001", BLOCK, f"a 1.3.0 exception on {missing} has no bound_sha256")
    if any(f.severity == BLOCK and not f.approved_by for f in res.findings):
        return res.finish()
    target = Path(path)
    side = target.with_name(target.name + ".sha256")
    from .audit import append_or_restore, snapshot
    saved = snapshot([target, side])
    target.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest.stamp_manifest(path)
    err = append_or_restore(path, "record", done, saved)
    if err:
        res.add("AUD-001", BLOCK, f"audit log could not be written: {err}")
        return res.finish()
    res.add("REC-002", INFO, done)
    return res.finish()


def _stamp(doc: dict, gate: str, status: str, why: str, commit: str = "") -> None:
    gates = doc.setdefault("gates", [])
    entry = next((g for g in gates if g.get("gate") == gate), None)
    if entry is None:
        entry = {"gate": gate}
        gates.append(entry)
    from .version import current
    entry.update(status=status, rationale=why[:500], recorded_by="command", checker_version=current())
    entry.pop("inputs_fingerprint", None)              # that belongs to a refresh; this result did not come from one
    if commit:
        entry["checked_at_commit"] = commit
    entry.pop("entry_hash", None)
    entry.pop("checker_seal", None)
    entry["entry_hash"] = manifest.gate_digest(entry)
    entry["checker_seal"] = manifest.checker_seal(entry)


def stamp_gate(path: str, gate: str, status: str, why: str, commit: str = "") -> Result:
    res = Result("stamp-gate", inputs={"manifest": path, "gate": gate, "status": status})
    doc = _load(path)
    _stamp(doc, gate, status, why, commit)
    return _save(path, doc, res, f"{gate} = {status} rationale={why}")


def repo_row(rows: list, repo: str) -> dict:
    """The repository entry for a name or a path, `.` included. Without `repo`, the first entry that has a path."""
    rows = [r for r in rows if isinstance(r, dict) and r.get("path")]
    if not repo:
        return rows[0] if rows else {}
    same = lambda p: str(Path(p).resolve()).lower()      # noqa: E731
    return next((r for r in rows if r.get("name") == repo or same(r["path"]) == same(repo)), {})


def stamp_push_gate(path: str, gate: str, status: str, why: str, repo: str) -> Result:
    """dco / branch_scope from their own command, with the commit they read (leaving COMMIT_PR needs it). A task with
    several changed repositories also gets the `gate:repository` stamp MAN-007 asks for."""
    from .gitio import head
    try:
        commit = head(repo)
    except (RuntimeError, OSError):
        commit = ""
    rows = manifest.changed_repos(_load(path))
    done = stamp_gate(path, gate, status, why, commit)
    row = repo_row(rows, repo)
    if len(rows) > 1 and row and row.get("name") and done.status != "FAIL":
        done = stamp_gate(path, f"{gate}:{row['name']}", status, why, commit)
    return done


def record_base_branch(path: str, repo: str, upstream: str) -> Result:
    """B137: `adlc branch --upstream <remote>/<branch>` names the base branch the person chose; keep it on the
    repository entry so `gates refresh` can run branch_scope. Nothing else wrote scope.repositories[].base_branch."""
    res = Result("base-branch", inputs={"manifest": path, "upstream": upstream})
    remote, _, name = upstream.partition("/")
    if not name:
        return res.finish()
    doc = _load(path)
    rows = [r for r in (doc.get("scope") or {}).get("repositories") or [] if isinstance(r, dict)]
    want = str(repo or "").replace("\\", "/").rstrip("/")
    row = next((r for r in rows if want and str(r.get("path") or "").replace("\\", "/").rstrip("/") == want), None)
    row = row or next((r for r in rows if r.get("path")), None)
    if row is None or (row.get("base_branch") == name and (row.get("upstream_remote") or "upstream") == remote):
        return res.finish()
    if row.get("base_branch") and row.get("base_branch") != name:
        res.add("REC-007", WARN, f"base_branch stays {row['base_branch']!r}: --upstream names {name!r}; a different "
                "base is a new decision, not a side effect of a check")
        return res.finish()
    row["base_branch"] = name
    row["upstream_remote"] = remote
    return _save(path, doc, res, f"scope.repositories[{row.get('name') or row.get('path')}].base_branch = {remote}/{name}")


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _is_agent(name: str) -> bool:
    who = name.lower()
    return who in manifest.agent_names() or who.startswith("agent:")


def review_record(path: str, review: str, result: str, reviewer: str | None = None,
                  condition: str | None = None, evidence: str | None = None) -> Result:
    res = Result("review-record", inputs={"manifest": path, "review": review, "result": result})
    doc = _load(path)
    spec = json.loads(manifest.SCHEMA.read_text(encoding="utf-8"))["properties"]["reviews"]["properties"]
    if review not in spec or "enum" not in spec[review]:
        res.add("REC-001", BLOCK, f"unknown review {review!r}: {', '.join(k for k, v in spec.items() if 'enum' in v)}")
        return res.finish()
    legal = [v for v in spec[review]["enum"] if v != "NOT_STARTED"]
    if result not in legal:
        hint = " (a review that found problems is FINDINGS)" if result.upper() == "FAIL" else ""
        res.add("REC-001", BLOCK, f"{review} cannot be {result!r}: {', '.join(legal)}{hint}")
        return res.finish()
    if review in ("design_readiness", "plan_readiness", "testcase_readiness") and os.environ.get("ADLC_SUBAGENT") != "1":
        from .task import plugin_off
        off = plugin_off(os.getcwd())
        res.add("REC-003", BLOCK, f"{review} is recorded only from the reviewer subagent"
                + (f"; and here the hook that marks it cannot run: {off}" if off else ""),
                remediation="the reviewer subagent runs this command itself; the hook marks a subagent's adlc "
                            "commands (Cursor preToolUse Shell, Claude Code Bash/PowerShell). The main session cannot record it")
        return res.finish()
    if review in ("implementation_review", "fresh_context_review") and os.environ.get("ADLC_SUBAGENT") == "1":
        expected = os.environ.get("ADLC_REVIEWER") or ""
        if not expected:
            res.add("REC-005", BLOCK, "the reviewer id comes from the subagent context (ADLC_REVIEWER), not a typed argument",
                    remediation="run it from the reviewer subagent's own Bash/PowerShell call; the hook sets "
                                "ADLC_REVIEWER to that subagent's id")
            return res.finish()
        if reviewer and reviewer != expected:                  # B121: a subagent cannot know its id; record the real one
            res.add("REC-005", INFO, f"--reviewer {reviewer!r} ignored: recorded as this subagent's id {expected!r}")
        reviewer = expected
    if result != "NOT_APPLICABLE" and not reviewer:
        res.add("REC-001", BLOCK, "pass --reviewer <context id of the reviewer>")
        return res.finish()
    if result == "PASS_WITH_LIMITATIONS":
        problem = _accepted_findings_problem(doc, review)
        if problem:
            res.add("REC-006", BLOCK, problem, remediation=(
                "record the findings (--findings, status fixed or accepted, with severity), and for each accepted one a "
                "known limitation a person accepted: adlc limitation add --lim <KL-id> --text <t> --follow-up <key> "
                "--by <person>; put its id in the finding as \"limitation\". A MAJOR finding is fixed, not accepted"))
            return res.finish()
    if result == "PASS_CONDITIONAL":
        if not (condition or "").strip() or not (evidence or "").strip() or not Path(evidence).is_file():
            res.add("REC-001", BLOCK, "PASS_CONDITIONAL needs --condition and --evidence <file that shows the condition was met>",
                    remediation="do not record PASS until the reviewer has re-checked")
            return res.finish()
        doc.setdefault("reviews", {}).setdefault("conditional", {})[review] = {
            "condition": condition.strip(), "evidence": str(Path(evidence).resolve())}
    authors = {a.lower() for a in (doc.get("implementation") or {}).get("authors", [])}
    reviews = doc.setdefault("reviews", {})
    people = reviews.setdefault("reviewers", {})
    if reviewer:
        if reviewer.lower() in authors:
            res.add("MAN-011", BLOCK, f"{reviewer} is an author of the change: no self-review")
            return res.finish()
        other = {"implementation_review": "fresh_context_review", "fresh_context_review": "implementation_review"}.get(review)
        if other and (people.get(other) or "").lower() == reviewer.lower():
            res.add("MAN-011", BLOCK, f"{reviewer} already did {other}: the second review needs a new context")
            return res.finish()
        people[review] = reviewer
    reviews[review] = result
    repos = (doc.get("scope") or {}).get("repositories") or []
    if repos and repos[0].get("path"):
        try:
            from .gitio import head, worktree_digest
            reviews.setdefault("reviewed_at_commit", {})[review] = head(repos[0]["path"])
            reviews.setdefault("reviewed_at_digest", {})[review] = worktree_digest(repos[0]["path"])
        except (RuntimeError, OSError):
            pass
    if review in ("design_readiness", "plan_readiness", "testcase_readiness"):
        _stamp(doc, review, {"PASS": "PASS", "FINDINGS": "FAIL", "WAIVED": "NOT_APPLICABLE",
                             "NOT_APPLICABLE": "NOT_APPLICABLE"}[result], f"review record {result}")
    return _save(path, doc, res, f"{review} = {result}" + (f" by {reviewer}" if reviewer else ""))


MINOR_SEVERITIES = {"MINOR", "LOW", "NIT", "TRIVIAL", "INFO"}


def _accepted_findings_problem(doc: dict, review: str) -> str:
    """PASS_WITH_LIMITATIONS (B100): the review found only MINOR problems, each one either fixed or accepted by a person
    as a known limitation with a follow-up. Anything else is FINDINGS. Stricter than recording PASS with a note."""
    rows = ((doc.get("reviews") or {}).get("findings") or {}).get(review)
    if not rows:
        return f"{review} has no recorded findings: PASS_WITH_LIMITATIONS lists what was accepted (otherwise PASS)"
    lims = {k.get("id"): k for k in doc.get("known_limitations") or [] if isinstance(k, dict)}
    accepted = 0
    for row in rows:
        fid, status = row.get("id"), row.get("status")
        if status == "open":
            return f"{fid} is still open"
        if status != "accepted":
            continue
        accepted += 1
        sev = str(row.get("severity") or "").upper()
        if sev not in MINOR_SEVERITIES:
            return f"{fid} is {sev or 'of unknown severity'}: only MINOR findings can be accepted"
        lim = lims.get(row.get("limitation"))
        if not lim:
            return f"{fid} names no recorded known limitation (\"limitation\": \"<KL-id>\")"
        if not (lim.get("follow_up") or lim.get("no_follow_up")):
            return f"{fid}: limitation {lim['id']} has no follow-up"
        if not lim.get("accepted_by") or _is_agent(lim["accepted_by"]):
            return f"{fid}: limitation {lim['id']} was not accepted by a person (limitation add --by <person>)"
    if not accepted:
        return f"{review}: no finding is accepted; with every finding fixed the result is PASS"
    return ""


def review_findings(path: str, review: str, findings_file: str) -> Result:
    """Keep each review's findings (id, severity, path, status) so the next review does not start from chat."""
    res = Result("review-findings", inputs={"manifest": path, "review": review, "file": findings_file})
    try:
        rows = json.loads(Path(findings_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        res.add("REC-001", BLOCK, f"findings file: {e}")
        return res.finish()
    if not isinstance(rows, list) or not rows:
        res.add("REC-001", BLOCK, "findings file must be a non-empty list")
        return res.finish()
    legal = {"open", "fixed", "accepted"}
    for row in rows:
        if not isinstance(row, dict) or not row.get("id") or row.get("status") not in legal:
            res.add("REC-001", BLOCK, "each finding needs id and status open, fixed, or accepted")
            return res.finish()
    doc = _load(path)
    doc.setdefault("reviews", {}).setdefault("findings", {})[review] = rows
    return _save(path, doc, res, f"{len(rows)} finding(s) for {review}")


def packet_submit(path: str, state: str, agent: str, context_id: str) -> Result:
    """Record the hash of a specialist packet at hand-back. A later edit outside Orchestrator notes is PKT-006."""
    from .packets import packet_path
    res = Result("packet-submit", inputs={"manifest": path, "state": state, "agent": agent})
    pkt = packet_path(path, state)
    try:
        text = pkt.read_text(encoding="utf-8")
    except OSError as e:
        res.add("REC-001", BLOCK, f"packets/{state}.md: {e}")
        return res.finish()
    if not agent or not context_id:
        res.add("REC-001", BLOCK, "pass --agent and --context-id")
        return res.finish()
    if state == "HANDOFF":
        from .brief import handoff_problems
        problems = handoff_problems(path, _load(path))
        if problems:
            res.add("HND-002", BLOCK, "; ".join(problems),
                    remediation="packets/HANDOFF.md needs ## Objective, ## Done, ## Decisions, ## Files, "
                                "## Checks, ## Open, ## Next, and the current state name")
            return res.finish()
    body = text.split("\n## Orchestrator notes", 1)[0]
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    doc = _load(path)
    # B155: refuse an oversized packet while its author still has the context to trim it (USE-007 found it only
    # after hand-back, and a second agent had to be started just to cut the packet down)
    from .usage import load_budget
    from . import packets
    cap = int(load_budget(doc).get("packet_max_chars", 20000))
    size = len(text) + sum(len(s.read_text(encoding="utf-8", errors="replace"))
                           for s in packets.siblings(pkt.parent, state))
    if size > cap:
        res.add("USE-007", BLOCK, f"packets/{state}.md (with {state}-*.md) is {size} chars, over packet_max_chars {cap}",
                remediation=f"keep ACs, FAIL findings and open questions in packets/{state}.md; move the detailed "
                            "facts to packets/FACTS.md (file:line facts the next agents read), then submit again; if the "
                            "person wants the larger packet, they run `adlc budget set --packet-max-chars <n> --approver "
                            "<name> --reason <why>` (never a script that edits the manifest)")
        return res.finish()
    evidence_paths = []
    for token in re.findall(r"evidence/[\w./-]+\.json", text.replace("\\", "/")):
        if (Path(path).parent / token).is_file():
            evidence_paths.append(token)
    doc.setdefault("packets", {})[state] = {"sha256": digest, "agent": agent, "context_id": context_id,
                                            "evidence_paths": evidence_paths}
    return _save(path, doc, res, f"packets/{state}.md submitted by {agent}")


APPROVAL_ACTIONS = frozenset({
    "design", "scope_change", "commit_pr", "push_and_pr", "deploy", "base_branch", "escalation_decision",
    "create_tracker_item", "reopen_tracker_item", "create_tracker_subtasks", "tracker_comment", "subtasks_waiver",
    "onboarding_review", "migration_review", "tool_permission", "regression_fix", "gate_exception",
    "standing", "worktree_exception", "test_change", "coverage_decision", "foreign_commit", "plan", "ship_adlc_files",
    "ignore_file_edit",
})


APPROVAL_WAIT_MIN = 30


def settle_requests(doc: dict, now: datetime | None = None) -> bool:
    """An open request with no answer for APPROVAL_WAIT_MIN minutes becomes a refusal."""
    now = now or datetime.now(timezone.utc)
    changed = False
    for rec in doc.get("approval_requests") or []:
        if rec.get("status") != "open":
            continue
        try:
            asked = datetime.fromisoformat(str(rec.get("requested_at") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if asked.tzinfo is None:
            asked = asked.replace(tzinfo=timezone.utc)
        if (now - asked).total_seconds() >= APPROVAL_WAIT_MIN * 60:
            rec["status"] = "refused"
            rec["refused_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            changed = True
    return changed


def persist_requests(path: str, doc: dict, summary: str) -> Result:
    return _save(path, doc, Result("approval-request", inputs={"manifest": path}), summary)


def end_session(doc: dict, session_id: str) -> int:
    """Drop allows kept for later actions when the task session changes. A standing approval stays."""
    old = doc.get("session_id")
    ended = 0
    if old and old != session_id:
        stamp = f"session-reset@{_now()}"
        for rec in doc.get("approvals") or []:
            if rec.get("for_later") and rec.get("session") == old and not rec.get("consumed_by"):
                rec["consumed_by"] = stamp
                ended += 1
    doc["session_id"] = session_id
    return ended


def approval_request(path: str, action: str, scope: str) -> Result:
    res = Result("approval-request", inputs={"manifest": path, "action": action, "scope": scope})
    if action not in APPROVAL_ACTIONS or not scope:
        res.add("REC-001", BLOCK, "a request names an approval action and the object it covers (--for and --scope)")
        return res.finish()
    doc = _load(path)
    settle_requests(doc)
    covered = any(a.get("for_later") and a.get("action") == action and a.get("scope") == scope
                  and not a.get("consumed_by") and a.get("session") and a.get("session") == doc.get("session_id")
                  for a in doc.get("approvals") or [])
    doc.setdefault("approval_requests", []).append({
        "action": action, "scope": scope, "requested_at": _now(),
        "status": "answered" if covered else "open", "session": doc.get("session_id") or "",
    })
    return _save(path, doc, res, f"approval request {action} {scope}" + (" answered by the session allow" if covered else ""))


def approval_list(path: str) -> Result:
    res = Result("approval-list", inputs={"manifest": path})
    doc = _load(path)
    if settle_requests(doc):
        saved = _save(path, doc, res, "approval request refused")
        if saved.status != "PASS":
            return saved
        doc = _load(path)
        res = Result("approval-list", inputs={"manifest": path})
    open_rows = [r for r in doc.get("approval_requests") or [] if r.get("status") == "open"]
    # I74: also what is recorded, so "did my approval save?" is one command, not a search of the manifest and audit log
    for kind in ("approvals", "exceptions"):
        for r in doc.get(kind) or []:
            if isinstance(r, dict):
                what = r.get("gate") if kind == "exceptions" else r.get("action")
                res.add("REC-002", INFO, f"recorded {kind[:-1]} {what} by {r.get('approver')} at {r.get('timestamp')}"
                        + (" (used)" if r.get("consumed_by") else ""))
    if not open_rows:
        res.summary = "no open approval requests"
        return res.finish()
    res.summary = "open approval requests: " + "; ".join(
        f"{r.get('action')} {r.get('scope')} since {r.get('requested_at')}" for r in open_rows)
    return res.finish()


def cancel_open_requests(path: str) -> Result:
    """Stopping the task cancels approval requests that are still open."""
    res = Result("approval-cancel", inputs={"manifest": path})
    doc = _load(path)
    expired = settle_requests(doc)
    now = _now()
    cancelled = 0
    for rec in doc.get("approval_requests") or []:
        if rec.get("status") == "open":
            rec["status"] = "cancelled"
            rec["cancelled_at"] = now
            cancelled += 1
    if not cancelled and not expired:
        res.summary = "no open approval requests"
        return res.finish()
    if cancelled and expired:
        summary = f"approval request refused; cancelled {cancelled} open approval request(s)"
    elif expired:
        summary = "approval request refused"
    else:
        summary = f"cancelled {cancelled} open approval request(s)"
    return _save(path, doc, res, summary)


def session_reset(path: str, session_id: str) -> Result:
    res = Result("approval-session", inputs={"manifest": path, "session": session_id})
    if not session_id:
        res.add("REC-001", BLOCK, "pass --session <id>")
        return res.finish()
    doc = _load(path)
    ended = end_session(doc, session_id)
    return _save(path, doc, res, f"session {session_id}; {ended} later allow(s) ended")


BUDGET_KEYS = ("per_state", "per_subagent", "context_warn", "context_warn_1m", "packet_max_chars", "wall_min")


def budget_set(path: str, values: dict[str, int], approver: str, reason: str, hot: list[str] | None = None) -> Result:
    """I118: the person sets a task's usage.budget overlay. HOTLIST-INTO-ADMIN had no command for per_subagent,
    context_warn or packet_max_chars, so the agent wrote three Python scripts into its scratchpad and the person ran them
    against task-manifest.json, around MAN-023. Each change is kept in usage.budget_changes with who, why and the old
    value. per_task stays a token_budget exception (`approval add --budget-limit`), as it always was."""
    res = Result("budget-set", inputs={"manifest": path, "values": dict(values)})
    values = {k: v for k, v in (values or {}).items() if v is not None}
    hot_caps: dict[str, int] = {}
    for item in hot or []:                     # I158: one state's cap, sized from the plan (`budget estimate`)
        state, _, n = str(item).partition("=")
        raw = n.strip().replace("_", "").replace(",", "")
        scale = {"k": 1_000, "m": 1_000_000, "g": 1_000_000_000}.get(raw[-1:].lower(), 1)
        try:
            hot_caps[state.strip()] = int(round(float(raw[:-1] if scale > 1 else raw) * scale))
        except ValueError:
            hot_caps[state.strip()] = 0
        if state.strip() not in manifest.load_workflow()["states"] or hot_caps[state.strip()] < 1:
            res.add("REC-001", BLOCK, f"--hot-state {item}: give STATE=N with a workflow state and a positive number")
            return res.finish()
    if not values and not hot_caps:
        res.add("REC-001", BLOCK, "pass at least one of: " + ", ".join(f"--{k.replace('_', '-')}" for k in BUDGET_KEYS))
        return res.finish()
    unknown = sorted(set(values) - set(BUDGET_KEYS))
    if unknown:
        res.add("REC-001", BLOCK, f"not a task budget setting: {', '.join(unknown)}")
        return res.finish()
    if not approver or not reason:
        res.add("REC-001", BLOCK, "budget set needs --approver <person> and --reason")
        return res.finish()
    if _is_agent(approver):
        res.add("MAN-010", BLOCK, f"{approver!r} is an agent: a budget limit is the person's decision")
        return res.finish()
    if os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("APR-003", BLOCK, "a budget limit is set only from a human terminal",
                remediation="the person runs adlc budget set; a subagent cannot")
        return res.finish()
    if any(int(v) < 1 for v in values.values()):
        res.add("REC-001", BLOCK, "a budget value is a positive number")
        return res.finish()
    doc = _load(path)
    usage = doc.setdefault("usage", {})
    budget = usage.setdefault("budget", {})
    log = usage.setdefault("budget_changes", [])
    when = _now()
    for key, value in sorted(values.items()):
        log.append({"key": key, "from": budget.get(key), "to": int(value), "by": approver, "reason": reason, "at": when})
        budget[key] = int(value)
        res.add("REC-002", INFO, f"usage.budget.{key} = {int(value):,} by {approver}")
    if hot_caps:
        from .usage import load_budget
        current = load_budget(doc)["hot_states"]          # keep the template's own hot states; raise only these
        merged = dict(current)
        for state, value in sorted(hot_caps.items()):
            log.append({"key": f"hot_states.{state}", "from": current.get(state), "to": value, "by": approver,
                        "reason": reason, "at": when})
            merged[state] = value
            res.add("REC-002", INFO, f"usage.budget.hot_states.{state} = {value:,} by {approver}")
        budget["hot_states"] = merged
    return _save(path, doc, res, "task budget set by " + approver)


def _path_like(word: str) -> bool:
    w = word.strip("'\"`()[]")
    return bool(w) and ("/" in w or "*" in w or bool(re.search(r"\.[A-Za-z0-9]{1,10}$", w))) and not w.endswith(":")


def approval_add(path: str, action: str, approver: str, reason: str, scope: str, gate: str | None = None,
                 exception: bool = False, follow_up: str | None = None, no_follow_up: str | None = None,
                 evidence: str | None = None, targets: list[str] | None = None,
                 gates: list[str] | None = None, expires: str | None = None, for_later: bool = False,
                 budget_limit: int | None = None, note: str | None = None, for_repo: bool = False) -> Result:
    res = _approval_add(path, action, approver, reason, scope, gate, exception, follow_up, no_follow_up, evidence,
                        targets, gates, expires, for_later, budget_limit, note, for_repo)
    if action == "plan" and not exception and res.status == "PASS":
        from .task import overlapping_tasks
        try:
            lines = overlapping_tasks(_load(path), path)
        except (OSError, ValueError):
            lines = []
        for line in lines:                                             # I194: before the work starts
            res.add("TSK-015", WARN, f"another open task works on the same thing: {line}. Decide their order now")
        if lines:
            res.summary = ""
            res.finish()
    return res


def _approval_add(path: str, action: str, approver: str, reason: str, scope: str, gate: str | None = None,
                  exception: bool = False, follow_up: str | None = None, no_follow_up: str | None = None,
                  evidence: str | None = None, targets: list[str] | None = None,
                  gates: list[str] | None = None, expires: str | None = None, for_later: bool = False,
                  budget_limit: int | None = None, note: str | None = None, for_repo: bool = False) -> Result:
    if exception and not action:
        action = "gate_exception"            # B156: --exception is a gate exception; --for is implied
    if exception and gate and not scope:
        scope = gate
    res = Result("approval-add", inputs={"manifest": path, "action": action, "approver": approver})
    if not action:
        res.add("REC-002", BLOCK, "pass --for <action> (the action the person approved); use one of: "
                + ", ".join(sorted(APPROVAL_ACTIONS)))
        return res.finish()
    if action not in APPROVAL_ACTIONS:
        res.add("REC-002", BLOCK, f"{action!r} is not a workflow approval; use one of: {', '.join(sorted(APPROVAL_ACTIONS))}")
        return res.finish()
    if _is_agent(approver):
        res.add("MAN-010", BLOCK, f"{approver!r} is an agent: approvals come from a human, name the person who said yes")
        return res.finish()
    if exception and not gate:
        res.add("REC-001", BLOCK, "an exception names the gate it covers: pass --gate")
        return res.finish()
    if action == "test_change" and not scope:
        # B165: TIN-009 clears only a test_change whose scope names the file, so an empty one is recorded and never honoured
        res.add("REC-001", BLOCK, "a test_change names the test file it covers: pass --target <repository-relative path>")
        return res.finish()
    if action == "test_change" and (any(ch.isspace() for ch in scope.strip()) or "," in scope):
        # B214: TIN-009 matches the scope against a file path, so a sentence is recorded and never honoured
        res.add("REC-001", BLOCK, f"a test_change scope is one test file's repository-relative path, not text: {scope[:80]!r}",
                remediation="pass --target <path>[,<path>...] (one record per file); put the explanation in --reason")
        return res.finish()
    if action == "scope_change" and not any(_path_like(w) for w in str(scope or "").replace(",", " ").split()):
        # B223: grants are read from the scope's words as path globs, so a sentence was recorded and granted nothing
        res.add("REC-001", BLOCK, f"a scope_change names the paths it allows, not text: {str(scope)[:80]!r}",
                remediation="pass --target <path>[,<path>...] (or path globs in --scope); put the explanation in --reason")
        return res.finish()
    if for_repo:
        from .exceptions import REPO_STANDING_GATES
        if not exception or gate not in REPO_STANDING_GATES or not follow_up or not scope or scope == gate \
                or any(ch.isspace() for ch in scope):
            res.add("REC-001", BLOCK, "--for-repo is an exception on " + ", ".join(sorted(REPO_STANDING_GATES))
                    + " that names the repository paths it is about (--scope api-test[,<path>]) and its follow-up "
                      "(--follow-up <ticket>)")
            return res.finish()
    if os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("APR-003", BLOCK, "an approval is recorded only from a human terminal",
                remediation="the person runs adlc approval add; a subagent cannot record it, even with a quoted answer")
        return res.finish()
    from .manifest import NEVER_WAIVABLE
    if exception and gate in NEVER_WAIVABLE:
        hint = {"secrets": "remove the value; a reviewed false positive goes in .adlc/secrets-allow.txt "
                           "(one `sha256:<fingerprint>` per line with a `# reason`; the fingerprint is in the finding)"}.get(
            gate, "clarify the requirement with the user and re-run the gate")
        res.add("REC-006", BLOCK, f"{gate} can never be waived, so an exception would be recorded and never honoured: {hint}")
        return res.finish()
    with manifest_lock(path):
        return _approval_add_locked(path, action, approver, reason, scope, gate, exception, follow_up,
                                    no_follow_up, evidence, targets, gates, expires, for_later, budget_limit, res, note,
                                    for_repo)


def _approval_add_locked(path, action, approver, reason, scope, gate, exception, follow_up,
                         no_follow_up, evidence, targets, gates, expires, for_later, budget_limit, res,
                         note=None, for_repo=False) -> Result:
    doc = _load(path)
    named = [t for t in (targets or []) if t]
    if named:
        open_ids = set()
        for rows in ((doc.get("reviews") or {}).get("findings") or {}).values():
            if isinstance(rows, list):
                open_ids.update(str(row.get("id")) for row in rows if isinstance(row, dict) and row.get("id"))
        extra = [t for t in named if t not in open_ids]
        if extra:
            res.add("APR-002", BLOCK, "approval targets a finding that is not open yet: " + ", ".join(extra),
                    remediation="approve only the ids the user named; a later finding needs a new approval")
            return res.finish()
    if action == "standing" and (not gates or not expires):
        res.add("REC-001", BLOCK, "a standing approval needs --gates and --expires")
        return res.finish()
    if for_later and (not scope or not doc.get("session_id")):
        res.add("REC-001", BLOCK, "a later allow names the object (--scope) and the task session (approval session --id)")
        return res.finish()
    settle_requests(doc)
    rec = {"action": action, "approver": approver, "approver_type": "human", "reason": reason, "scope": scope, "timestamp": _now()}
    if action == "plan":
        # I127: the person approves the plan as it stands. Its approved_paths are copied, so a path added afterwards is
        # not approved by this yes. The copy grants the plan's named sensitive areas (no scope_change per file) and
        # lets new and moved tests under it into the test freeze (no test_change per file); an edit to an accepted
        # test still needs its own test_change.
        covers = list((doc.get("scope") or {}).get("approved_paths") or [])
        if not covers:
            res.add("REC-001", BLOCK, "a plan approval covers scope.approved_paths, and it is empty: the plan lists "
                                      "them first (adlc scope set --path ...)")
            return res.finish()
        rec["covers"] = covers
    if for_later:
        rec["for_later"] = True
        rec["session"] = doc.get("session_id")
    for req in doc.get("approval_requests") or []:
        if req.get("status") == "open" and req.get("action") == action and (not scope or req.get("scope") == scope):
            req["status"] = "answered"
    for key, val in (("gate", gate), ("follow_up", follow_up), ("no_follow_up", no_follow_up),
                     ("human_evidence", evidence), ("expires", expires), ("note", note)):
        if val:
            rec[key] = val
    if budget_limit:
        if gate != "token_budget" or not exception:
            res.add("REC-001", BLOCK, "--budget-limit belongs to an exception on gate token_budget")
            return res.finish()
        rec["budget_limit"] = int(budget_limit)
    if exception and gate == "token_budget":
        from .usage import recorded_spend
        spent = recorded_spend(path)
        if spent:
            rec["budget_spent"] = spent          # without --budget-limit the exception covers this plus one per_task
    if named:
        rec["targets"] = named
    if gates:
        rec["gates"] = gates
        rec["task_id"] = doc.get("task_id")
    if for_repo:
        rec["repo_standing"] = True
    if exception:
        from .exceptions import bind
        bind(rec)
    doc.setdefault("exceptions" if exception else "approvals", []).append(rec)
    return _save(path, doc, res,
                 f"{'exception' if exception else 'approval'} {gate if exception and gate else action} by {approver} "
                 f"file={path} reason={reason} timestamp={rec['timestamp']}")


def defer_gates(path: str, gates: list[str], to_task: str, by: str, reason: str) -> Result:
    """Defer gates to a later task that will run them (I55): one exception per gate, `deferred_to` that task. The later
    task cannot reach COMMIT_PR until each of these gates PASSES there, not excepted again (DEF-001), so the check is
    moved, never dropped."""
    res = Result("defer", inputs={"manifest": path, "gates": gates, "to": to_task})
    if _is_agent(by) or os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("MAN-010", BLOCK, f"{by!r}: a person defers a gate, from their own terminal")
        return res.finish()
    gates = [g for g in dict.fromkeys(gates) if g]
    if not gates or not to_task or not reason:
        res.add("REC-001", BLOCK, "defer needs gates, the task that verifies them, and the reason")
        return res.finish()
    from .manifest import NEVER_WAIVABLE
    never = [g for g in gates if g in NEVER_WAIVABLE]
    if never:
        res.add("REC-006", BLOCK, f"{', '.join(never)} can never be deferred: run it in this task")
        return res.finish()
    doc = _load(path)
    if to_task == doc.get("task_id"):
        res.add("REC-001", BLOCK, "a gate is deferred to another task, not to this one")
        return res.finish()
    now = _now()
    exc = doc.setdefault("exceptions", [])
    from .exceptions import bind, live
    for g in gates:
        held = False
        for e in exc:
            if e.get("gate") != g or e.get("deferred_to") != to_task or e.get("removed_at"):
                continue
            if live(e, doc):
                held = True
                continue
            e["removed_at"] = now
            e["removed_by"] = by
            e["removed_reason"] = "the grant no longer matches; a new deferral replaces it"
        if held:
            continue
        exc.append({"action": "gate_exception", "approver": by, "approver_type": "human", "reason": reason,
                    "scope": f"{g} of {doc.get('task_id')}, verified by {to_task}", "timestamp": now, "gate": g,
                    "follow_up": to_task, "deferred_to": to_task})
        bind(exc[-1])
    return _save(path, doc, res, f"deferred {', '.join(gates)} to {to_task} by {by}")


def approval_remove(path: str, gate: str, approver: str, reason: str) -> Result:
    """Retire a gate exception and keep who removed it. A removed exception no longer satisfies MAN-012."""
    res = Result("approval-remove", inputs={"manifest": path, "gate": gate, "approver": approver})
    if _is_agent(approver):
        res.add("MAN-010", BLOCK, f"{approver!r} is an agent: only a person can remove an exception")
        return res.finish()
    doc = _load(path)
    found = next((e for e in doc.get("exceptions") or [] if e.get("gate") == gate and not e.get("removed_at")), None)
    if found is None:
        res.add("REC-001", BLOCK, f"no open exception for gate {gate}")
        return res.finish()
    found["removed_at"] = _now()
    found["removed_by"] = approver
    found["removed_reason"] = reason
    return _save(path, doc, res, f"exception on {gate} removed by {approver}")


def approval_retire(path: str, action: str, approver: str, reason: str) -> Result:
    """B170: retire approval records of one action that lack a required field. A test_change recorded before B165
    kept an empty scope, and MAN-005 then blocked every later transition with no command to clear it. Only an
    incomplete record can be retired: it moves to `retired_approvals` with who retired it and why, so no gate reads it
    and the history stays. A complete approval is never removed."""
    res = Result("approval-retire", inputs={"manifest": path, "action": action, "approver": approver})
    if _is_agent(approver):
        res.add("MAN-010", BLOCK, f"{approver!r} is an agent: only a person can retire an approval")
        return res.finish()
    doc = _load(path)
    at = _now()
    count = 0
    # B188: an exception can be incomplete too. HOTLIST-INTO-ADMIN's token_budget exception, recorded through an older
    # CLI, had no scope; MAN-005 blocked every transition, and `--for gate_exception` looked only at approvals.
    for key, kind in (("approvals", "approval"), ("exceptions", "exception")):
        keep, gone = [], []
        for rec in doc.get(key) or []:
            missing = [k for k in manifest.APPROVAL_FIELDS if not rec.get(k)]
            (gone if rec.get("action") == action and missing else keep).append(rec)
        for rec in gone:
            missing = [k for k in manifest.APPROVAL_FIELDS if not rec.get(k)]
            rec.update({"retired_at": at, "retired_by": approver, "retired_reason": reason, "retired_missing": missing})
            gate = f" on {rec.get('gate')}" if rec.get("gate") else ""
            res.add("REC-002", INFO, f"retired {action} {kind}{gate} of {rec.get('timestamp') or '?'} "
                                     f"(missing {', '.join(missing)}): {str(rec.get('reason', ''))[:80]}")
        if gone:
            doc[key] = keep
            doc.setdefault(f"retired_{key}", []).extend(gone)
            count += len(gone)
    if not count:
        res.add("REC-001", BLOCK, f"no incomplete {action} approval or exception to retire: a complete record stays")
        return res.finish()
    return _save(path, doc, res, f"{count} incomplete {action} record(s) retired by {approver}")


def tracker_preview(path: str) -> Result:
    """Say what a tracker write would create. The write itself waits for the matching approval."""
    res = Result("tracker-preview", inputs={"manifest": path})
    doc = _load(path)
    kinds = []
    try:
        from .manifest import subtask_kinds
        kinds = subtask_kinds(manifest.Ctx(doc))
    except Exception:
        kinds = []
    key = (doc.get("tracker") or {}).get("key") or "(new parent)"
    res.add("TRK-001", INFO, f"will create 1 parent and {len(kinds)} sub-tasks: {key}: " + ", ".join(kinds))
    have = {a.get("action") for a in doc.get("approvals") or []}
    if "create_tracker_item" not in have:
        res.add("TRK-002", BLOCK, "record approval create_tracker_item before any tracker write")
    return res.finish()


def _github_state(key: str, url: str) -> str:
    """open | closed as GitHub says, or "" when it cannot be read (no gh, no sign-in, no network, a bare #N)."""
    import shutil
    import subprocess
    m = manifest.GITHUB_ITEM_URL.search(url or "") or re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", key or "")
    if not m or not shutil.which("gh"):
        return ""
    try:
        out = subprocess.run(["gh", "issue", "view", m.group(2), "--repo", m.group(1), "--json", "state"],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        state = str(json.loads(out.stdout).get("state") or "").upper() if out.returncode == 0 else ""
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return ""
    return {"OPEN": "open", "CLOSED": "closed", "MERGED": "closed"}.get(state, "")


def _reopen_approval(doc: dict, key: str) -> dict | None:
    """The person's unused yes to reopening this ticket: its scope names the key (or `#N` of a GitHub key)."""
    from .branch import key_pattern
    return next((a for a in doc.get("approvals") or [] if manifest._approval_live(doc, a, "reopen_tracker_item")
                 and key_pattern(key).search(str(a.get("scope") or ""))), None)


def _set_ticket_state(doc: dict, state: str, res: Result) -> bool:
    """Record open | closed. A closed ticket becomes open only on the person's yes, which is then used up."""
    t = doc["tracker"]
    if t.get("state") == "closed" and state == "open":
        yes = _reopen_approval(doc, t["key"])
        if yes is None:
            res.add("TRK-003", BLOCK, f"{t['key']} was closed: the person confirms reopening it first",
                    remediation=manifest.REOPEN_FIX)
            return False
        yes["consumed_by"] = f"reopened@{_now()}"
        t["reopened"] = {"approver": yes.get("approver"), "reason": yes.get("reason"), "at": _now()}
    t["state"], t["state_at"] = state, _now()
    if state == "closed":
        res.add("TRK-003", WARN, f"{t['key']} is closed: ask the person whether to reopen it", remediation=manifest.REOPEN_FIX)
    return True


def tracker_state(path: str, state: str | None = None) -> Result:
    """Record whether the linked ticket is open or closed. GitHub's own answer wins over --state."""
    res = Result("tracker-state", inputs={"manifest": path})
    with manifest_lock(path):
        doc = _load(path)
        t = doc.get("tracker") or {}
        if not t.get("key"):
            res.add("REC-001", BLOCK, "no ticket is linked", remediation="adlc tracker link")
            return res.finish()
        real = _github_state(t["key"], t.get("url") or "") if t.get("system") == "github" else ""
        if real and state and real != state:
            res.add("TRK-003", BLOCK, f"GitHub says {t['key']} is {real}, not {state}")
            return res.finish()
        state = real or state
        if not state:
            res.add("REC-001", BLOCK, f"cannot read whether {t['key']} is open or closed",
                    remediation="read the ticket, then adlc tracker state --state open|closed")
            return res.finish()
        if not _set_ticket_state(doc, state, res):
            return res.finish()
        return _save_locked(path, doc, res, f"ticket {t['key']} is {state}")


def tracker_link(path: str, key: str, url: str, confirmed_by: str, title: str | None = None,
                 system: str | None = None, state: str | None = None) -> Result:
    """`--title` records the ticket's title (B148: MOSIP-45835 kept T3's title copied from its manifest, and no command
    wrote tracker.title). A re-link with only --title keeps the recorded key and URL."""
    res = Result("tracker-link", inputs={"manifest": path, "key": key})
    if _is_agent(confirmed_by):
        res.add("MAN-010", BLOCK, f"{confirmed_by!r} is an agent: a person confirms the tracker link")
        return res.finish()
    doc = _load(path)
    t = doc.setdefault("tracker", {})
    key, url = key or t.get("key") or "", url or t.get("url") or ""
    system, key = manifest.tracker_identity(url, key, system or t.get("system") or "")   # B151: link sets the system
    if not key:
        res.add("REC-001", BLOCK, "pass --key: no tracker key is recorded on this task")
        return res.finish()
    if system not in manifest.TRACKER_KEY:
        res.add("REC-001", BLOCK, f"cannot tell whether {key!r} is a GitHub or Jira item: pass --system github|jira "
                "or the item's --url")
        return res.finish()
    if not manifest.TRACKER_KEY[system].match(key):
        res.add("REC-001", BLOCK, f"{key!r} is not a {system} key "
                f"({'owner/repo#N or #N' if system == 'github' else 'PROJ-123'})")
        return res.finish()
    if t.get("key") and t["key"] != key and manifest.tracker_identity(t.get("url") or "", t["key"], system)[1] != key:
        for field in ("title", "state", "state_at", "reopened"):      # they belong to their ticket: do not keep another's
            t.pop(field, None)
    t.pop("waived", None)
    t.update(system=system, key=key, url=url, confirmed_by=confirmed_by, linked_at=_now())
    if title is not None:
        t["title"] = " ".join(title.split())
    carried = inherit_subtasks_waiver(doc)
    if carried:
        res.add("REC-002", INFO, carried)
    state = (_github_state(key, url) if system == "github" else "") or state
    if state and state != t.get("state") and not _set_ticket_state(doc, state, res):
        return res.finish()
    if not t.get("state"):
        res.add("TRK-003", WARN, f"it is not recorded whether {key} is open or closed",
                remediation="adlc tracker state --state open|closed")
    return _save(path, doc, res, f"tracker {key}" + (f": {t['title'][:60]}" if t.get("title") else ""))


def inherit_subtasks_waiver(doc: dict) -> str:
    """I127: a task made with --inherit that links the same ticket as its source keeps the person's subtasks waiver.
    SYNCDATA-INTO-ADMIN linked #1384 like HOTLIST-INTO-ADMIN, whose waiver says #1384 alone tracks the consolidation,
    and was asked for the same waiver again. Another ticket gets no waiver (B105: the tracker record itself never
    carries over)."""
    src_id = doc.get("inherited_from")
    t = doc.get("tracker") or {}
    if not src_id or not t.get("key") or t.get("subtasks_waived"):
        return ""
    from .task import _load as load_task
    _, src, _ = load_task(src_id)
    st = (src or {}).get("tracker") or {}
    waiver = st.get("subtasks_waived")
    same = st.get("key") and manifest.tracker_identity(st.get("url") or "", st["key"], st.get("system") or "")[1] == \
        manifest.tracker_identity(t.get("url") or "", t["key"], t.get("system") or "")[1]
    if not waiver or not same:
        return ""
    t["subtasks_waived"] = {**waiver, "inherited_from": src_id}
    return f"subtasks waiver carried from {src_id} (same ticket {t['key']}, by {waiver.get('approver')})"


def batch_record(path: str, batch_id: str, status: str, files: list[str], containers: list[str],
                 evidence: str) -> Result:
    """Record one implementation batch so a stopped session can see what finished."""
    res = Result("batch-record", inputs={"manifest": path, "id": batch_id})
    legal = {"running", "done", "stopped"}
    if not batch_id or status not in legal:
        res.add("REC-001", BLOCK, f"pass --id and --status one of {', '.join(sorted(legal))}")
        return res.finish()
    doc = _load(path)
    rows = doc.setdefault("implementation", {}).setdefault("batches", [])
    row = {"id": batch_id, "status": status, "files": files, "containers": containers, "evidence": evidence}
    rows[:] = [r for r in rows if r.get("id") != batch_id] + [row]
    from .change_scope import _match
    approved = (doc.get("scope") or {}).get("approved_paths") or []
    outside = [f for f in files if approved and not any(_match(f.replace("\\", "/"), p) for p in approved)]
    if outside:
        res.add("REC-004", WARN, "batch files outside approved_paths: " + ", ".join(outside[:5]))
    return _save(path, doc, res, f"batch {batch_id} = {status}")


TRIAGE_CLASSES = ("AUTOMATION", "CODE_UNDER_CHANGE", "APPLICATION", "TEST_DATA", "ENVIRONMENT", "SPECIFICATION",
                  "UNKNOWN", "SECURITY")


def triage_record(path: str, classification: str, hypothesis: str, evidence: list[str],
                  fingerprint: str | None = None) -> Result:
    """B125: the failure analyst's classification, the only way to set repair.classification (it gates the repair
    loops and forced escalation). The repair attempt itself is counted when the task enters IMPLEMENTATION."""
    res = Result("triage", inputs={"manifest": path, "classification": classification})
    doc = _load(path)
    if doc.get("current_state") != "FAILURE_TRIAGE":
        res.add("TRI-001", BLOCK, f"triage is recorded in FAILURE_TRIAGE; the task is in {doc.get('current_state')}",
                remediation="adlc manifest <manifest> --to FAILURE_TRIAGE --apply first")
        return res.finish()
    if classification not in TRIAGE_CLASSES:
        res.add("REC-001", BLOCK, f"--class must be one of {', '.join(TRIAGE_CLASSES)}")
        return res.finish()
    task_dir = Path(path).resolve().parent
    missing = [e for e in evidence if not (Path(e) if Path(e).is_absolute() else task_dir / e).exists()]
    if not hypothesis.strip() or not evidence or missing:
        res.add("TRI-002", BLOCK, "a classification needs --hypothesis and at least one --evidence that exists"
                + (f" (not found: {', '.join(missing)})" if missing else ""),
                remediation="--evidence takes a path relative to the task folder (evidence/system-tests.json) or absolute")
        return res.finish()
    rep = doc.setdefault("repair", {"attempt_count": 0, "dev_attempt_count": 0, "attempt_history": []})
    rep["classification"] = classification
    if fingerprint:
        rep["failure_fingerprint"] = fingerprint
    rep["triage"] = {"classification": classification, "hypothesis": hypothesis.strip(), "evidence_refs": evidence,
                     "at": _now(), "by": os.environ.get("ADLC_REVIEWER") or "main"}
    return _save(path, doc, res, f"repair.classification = {classification}")


def impl_record(path: str, exception_reuse: str, hot_path_notes: str) -> Result:
    """Record implementation.robustness. Both fields are required before the robustness gate can pass."""
    res = Result("impl-record", inputs={"manifest": path})
    if not (exception_reuse or "").strip() or not (hot_path_notes or "").strip():
        res.add("REC-001", BLOCK, "pass --reuse <handler file:line> and --notes <why this is not an extra round-trip>")
        return res.finish()
    doc = _load(path)
    rob = doc.setdefault("implementation", {}).setdefault("robustness", {})
    rob["exception_reuse"] = exception_reuse.strip()
    rob["hot_path_notes"] = hot_path_notes.strip()
    return _save(path, doc, res, "implementation.robustness recorded")


def input_ready(path: str) -> Result:
    """input_readiness: the ticket is linked. The design packet is checked later, at DESIGN."""
    res = Result("input-readiness", inputs={"manifest": path})
    doc = _load(path)
    tracker = doc.get("tracker") or {}
    if not (tracker.get("key") or tracker.get("url") or manifest.ticket_waived(doc)):
        res.add("REC-001", BLOCK, "input_readiness needs tracker.key or tracker.url: the ticket cannot be waived",
                remediation="adlc tracker link, or create the ticket on approval create_tracker_item")
        return res.finish()
    _stamp(doc, "input_readiness", "PASS", "tracker linked")
    return _save(path, doc, res, "input_readiness = PASS")


def quality_gate(path: str) -> Result:
    """quality_gate: every template required gate is PASS, NOT_APPLICABLE, or waived (same rule as MAN-012)."""
    from . import manifest as man
    res = Result("quality-gate", inputs={"manifest": path})
    doc = _load(path)
    probe = Result("quality-gate")
    man._required_gates(man.Ctx(doc), probe)
    missing = [f.message for f in probe.findings if f.severity == BLOCK]
    status = "FAIL" if missing else "PASS"
    for msg in missing:
        res.add("QG-001", BLOCK, msg)
    _stamp(doc, "quality_gate", status, "adlc quality-gate")
    saved = _save(path, doc, Result("quality-gate", inputs=res.inputs), f"quality_gate = {status}")
    saved.findings = res.findings + saved.findings
    saved.summary = ""
    return saved.finish()


_EARS = re.compile(r"(?is)\bWHEN\b.+\bTHE SYSTEM SHALL\b.+")


def ac_import(path: str, source: str) -> Result:
    """Read `AC-1: text` lines (or a markdown table cell) from a packet and record each one."""
    res = Result("ac-import", inputs={"manifest": path, "source": source})
    try:
        text = Path(source).read_text(encoding="utf-8")
    except OSError as e:
        res.add("REC-001", BLOCK, f"cannot read {source}: {e}")
        return res.finish()
    found = re.findall(r"(?:^|\|)\s*(AC-\d+)\s*[:|]\s*([^|\n]+)", text, re.M)
    if not found:
        res.add("REC-001", BLOCK, f"no AC-N: text lines in {source}")
        return res.finish()
    doc = _load(path)
    acs = doc.setdefault("requirements", {}).setdefault("acceptance_criteria", [])
    pending: list[tuple[str, str]] = []
    skipped: list[str] = []
    for ac_id, body in found:
        body = body.strip()
        if any(a.get("id") == ac_id for a in acs) or not body:
            continue
        if not _EARS.search(body):
            skipped.append(ac_id)
            continue
        pending.append((ac_id, body))
    if skipped:
        res.add("REC-001", BLOCK,
                "an acceptance criterion is one sentence: WHEN <event> THE SYSTEM SHALL <response> ("
                + ", ".join(skipped) + ")")
        return res.finish()
    if not pending:
        res.add("REC-001", BLOCK, "every AC id in the file is already on the manifest")
        return res.finish()
    for ac_id, body in pending:
        acs.append({"id": ac_id, "text": body})
    return _save(path, doc, res, f"{len(pending)} acceptance criterion(s) from {Path(source).name}")


_CASE = re.compile(r"<testcase\b([^>]*)(?<!/)>(.*?)</testcase>|<testcase\b([^>]*)/>", re.S)


def import_results(path: str, source: str) -> Result:
    """Copy Surefire/TestNG `TEST-*.xml` results into test_results. A failure or error is FAIL."""
    res = Result("import-results", inputs={"manifest": path, "source": source})
    root = Path(source)
    files = [root] if root.is_file() else sorted(root.rglob("TEST-*.xml"))
    if not files:
        res.add("REC-001", BLOCK, f"no TEST-*.xml under {source}")
        return res.finish()
    results: dict[str, str] = {}
    for xml in files:
        try:
            text = xml.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in _CASE.finditer(text):
            attrs = match.group(1) if match.group(1) is not None else match.group(3)
            body = match.group(2) or ""
            name = re.search(r'\bname="([^"]+)"', attrs or "")
            cls = re.search(r'\bclassname="([^"]+)"', attrs or "")
            if not name:
                continue
            key = f"{cls.group(1)}.{name.group(1)}" if cls else name.group(1)
            if re.search(r"<skipped\b", body):
                results[key] = "SKIP"
            elif re.search(r"<failure\b|<error\b", body):
                results[key] = "FAIL"
            else:
                results[key] = "PASS"
    if not results:
        res.add("REC-001", BLOCK, f"no <testcase> in {source}")
        return res.finish()
    doc = _load(path)
    doc.setdefault("test_results", {}).update(results)
    return _save(path, doc, res, f"{len(results)} test result(s)")


def ac_add(path: str, ac_id: str, text: str, api: bool = False, nfr: bool = False) -> Result:
    res = Result("ac-add", inputs={"manifest": path, "id": ac_id})
    if not _EARS.search(text or ""):
        res.add("REC-001", BLOCK, "an acceptance criterion is one sentence: WHEN <event> THE SYSTEM SHALL <response>")
        return res.finish()
    doc = _load(path)
    req = doc.setdefault("requirements", {})
    acs = req.setdefault("acceptance_criteria", [])
    if any(a.get("id") == ac_id for a in acs):
        res.add("REC-001", BLOCK, f"acceptance criterion {ac_id} already exists")
        return res.finish()
    row = {"id": ac_id, "text": text}
    if api:
        row["api"] = True
    if nfr:
        row["nfr"] = True
    acs.append(row)
    return _save(path, doc, res, f"acceptance criterion {ac_id}")


def ac_amend(path: str, ac_id: str, text: str, by: str, reason: str) -> Result:
    """I68: restate an acceptance criterion the person changed (e.g. a startup baseline design showed impossible).
    Before, `ac add` refused the id, so a reworded criterion became a near-duplicate. The old text stays in
    `amended[]` with who changed it and why; the person runs it (APR-003)."""
    res = Result("ac-amend", inputs={"manifest": path, "id": ac_id})
    if _is_agent(by) or os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("MAN-010", BLOCK, f"{by!r}: the person amends an acceptance criterion, not an agent")
        return res.finish()
    if not by or not reason:
        res.add("REC-001", BLOCK, "ac amend needs --by <person> and --reason")
        return res.finish()
    if not _EARS.search(text or ""):
        res.add("REC-001", BLOCK, "an acceptance criterion is one sentence: WHEN <event> THE SYSTEM SHALL <response>")
        return res.finish()
    doc = _load(path)
    acs = (doc.get("requirements") or {}).get("acceptance_criteria") or []
    row = next((a for a in acs if isinstance(a, dict) and a.get("id") == ac_id), None)
    if row is None:
        res.add("REC-001", BLOCK, f"no acceptance criterion {ac_id} to amend; `ac add` records a new one")
        return res.finish()
    if row.get("text") == text:
        res.add("REC-001", BLOCK, f"{ac_id} already says that")
        return res.finish()
    row.setdefault("amended", []).append({"text": row.get("text"), "by": by, "reason": reason, "at": _now()})
    row["text"] = text
    return _save(path, doc, res, f"acceptance criterion {ac_id} amended by {by}")


def ac_remove(path: str, ac_id: str, by: str, reason: str) -> Result:
    """I96: the person drops an acceptance criterion (PMS-INTO-ADMIN: a design change removed the rollback-image AC-7,
    and `ac` could only add, amend or import, so the dropped criterion still needed a trace at every later gate). The
    row moves to `requirements.retired_criteria` with who removed it and why; no gate reads it there."""
    res = Result("ac-remove", inputs={"manifest": path, "id": ac_id})
    if _is_agent(by) or os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("MAN-010", BLOCK, f"{by!r}: the person removes an acceptance criterion, not an agent")
        return res.finish()
    if not by or not reason:
        res.add("REC-001", BLOCK, "ac remove needs --by <person> and --reason")
        return res.finish()
    doc = _load(path)
    req = doc.setdefault("requirements", {})
    acs = req.get("acceptance_criteria") or []
    row = next((a for a in acs if isinstance(a, dict) and a.get("id") == ac_id), None)
    if row is None:
        res.add("REC-001", BLOCK, f"no acceptance criterion {ac_id} to remove")
        return res.finish()
    req["acceptance_criteria"] = [a for a in acs if a is not row]
    req.setdefault("retired_criteria", []).append(dict(row, removed_by=by, removed_reason=reason, removed_at=_now()))
    res.add("REC-002", INFO, f"{ac_id} removed; a testcase or matrix row that still traces it should be updated")
    return _save(path, doc, res, f"acceptance criterion {ac_id} removed by {by}")


AC_LINK_FIELDS = {"unit": "test_ids", "component": "component_test_ids", "system": "system_test_ids"}


def ac_link(path: str, ac_id: str, tests: list[str], kind: str = "unit", code: list[str] | None = None) -> Result:
    """I117: the supported way to trace an acceptance criterion to its tests and code. PMS-INTO-ADMIN hand-edited
    task-manifest.json to close nine TRC gaps, saw MAN-023 would flag it, and reverted. Ids are kept as given and added
    once; the traceability gate still needs a PASS result for each, so a link alone proves nothing."""
    res = Result("ac-link", inputs={"manifest": path, "id": ac_id, "kind": kind})
    field = AC_LINK_FIELDS.get(kind)
    if not field:
        res.add("REC-001", BLOCK, f"--kind {kind!r}: use unit, component or system")
        return res.finish()
    tests = [t.strip() for t in tests or [] if t and t.strip()]
    code = [c.strip() for c in code or [] if c and c.strip()]
    if not tests and not code:
        res.add("REC-001", BLOCK, "ac link needs --test <Class#method or rig case id> and/or --code <path[:line]>")
        return res.finish()
    doc = _load(path)
    acs = (doc.get("requirements") or {}).get("acceptance_criteria") or []
    row = next((a for a in acs if isinstance(a, dict) and a.get("id") == ac_id), None)
    if row is None:
        res.add("REC-001", BLOCK, f"no acceptance criterion {ac_id}", remediation="adlc ac add --ac AC-N --text ...")
        return res.finish()
    added = []
    for key, items in ((field, tests), ("code_refs", code)):
        if not items:
            continue
        have = row.setdefault(key, [])
        for item in items:
            if item.lower() not in {h.lower() for h in have}:
                have.append(item)
                added.append(f"{key} {item}")
    if not added:
        res.add("REC-002", INFO, f"{ac_id}: already linked")
        return res.finish()
    res.add("REC-002", INFO, f"{ac_id}: " + "; ".join(added))
    return _save(path, doc, res, f"acceptance criterion {ac_id} linked")


def scope_set(path: str, paths: list[str], base_commit: str | None = None, repo: str | None = None) -> Result:
    res = Result("scope-set", inputs={"manifest": path})
    doc = _load(path)
    scope = doc.setdefault("scope", {})
    if repo:
        return _repo_base(path, doc, repo, base_commit, res)
    if paths:
        approved = scope.setdefault("approved_paths", [])
        for item in paths:
            if item not in approved:
                approved.append(item)
    if base_commit:
        scope["base_commit"] = base_commit
    if not paths and not base_commit:
        res.add("REC-001", BLOCK, "pass --path or --commit")
        return res.finish()
    return _save(path, doc, res, "scope updated")


def _repo_base(path: str, doc: dict, name: str, commit: str | None, res: Result) -> Result:
    """B236: the base of one scope.repositories[] entry. A second repository (mosip-config beside admin-services) had
    none and no command set it, so every repository gate stayed NOT_RUN (GAT-004)."""
    from .gitio import git as _git
    entries = (doc.get("scope") or {}).get("repositories") or []
    entry = next((e for e in entries if e.get("name") == name), None)
    if entry is None:
        res.add("REC-001", BLOCK, f"no repository {name!r} in scope.repositories: "
                                  + (", ".join(e.get("name", "?") for e in entries) or "none"))
        return res.finish()
    if not commit:
        res.add("REC-001", BLOCK, "pass --commit with --repo")
        return res.finish()
    try:
        sha = _git(entry.get("path") or ".", "rev-parse", "--verify", f"{commit}^{{commit}}").strip()
    except RuntimeError:
        res.add("REC-001", BLOCK, f"{commit!r} is not a commit in {name} ({entry.get('path') or 'no path'})")
        return res.finish()
    entry.update(baseline_commit=sha, base_ref=commit)
    return _save(path, doc, res, f"{name}: base {sha[:10]}")


TEST_PLAN_KINDS = ("branch-deployed-env", "local-stack", "post-merge-deferred", "local-test-rig")


def test_plan_set(path: str, kind: str | None = None, environment: str | None = None,
                  suites: list[str] | None = None, cases: list[str] | None = None) -> Result:
    """B107: write test_plan through adlc. Before, no command wrote it, so the person was asked to hand-edit the
    manifest, which MAN-023 then reports as tampering."""
    res = Result("test-plan-set", inputs={"manifest": path})
    if not (kind or environment or suites or cases):
        res.add("REC-001", BLOCK, "pass --kind, --environment, --suite or --case")
        return res.finish()
    if kind and kind not in TEST_PLAN_KINDS:
        res.add("REC-001", BLOCK, f"--kind {kind!r}: one of {', '.join(TEST_PLAN_KINDS)}")
        return res.finish()
    doc = _load(path)
    plan = doc.setdefault("test_plan", {})
    if kind:
        plan["environment_kind"] = kind
    if environment:
        plan["environment"] = environment
    for key, items in (("regression_suites", suites), ("new_cases", cases)):
        if items:
            rows = plan.setdefault(key, [])
            rows.extend(i for i in items if i not in rows)
    return _save(path, doc, res, f"test_plan updated ({plan.get('environment_kind') or 'no kind'})")


def decision_add(path: str, key: str, value: str, by: str, source: str, reopen: bool = False) -> Result:
    res = Result("decision-add", inputs={"manifest": path, "key": key})
    if _is_agent(by):
        res.add("MAN-010", BLOCK, f"{by!r} is an agent: a person records the decision")
        return res.finish()
    doc = _load(path)
    rows = doc.setdefault("decisions", [])
    row = next((d for d in rows if d.get("key") == key), None)
    if reopen:
        if row is None:
            res.add("REC-001", BLOCK, f"no decision {key} to reopen")
            return res.finish()
        row.update(value=value, by=by, source=source, status="reopened", at=_now())
    elif row is None:
        rows.append({"key": key, "value": value, "by": by, "source": source, "status": "open", "at": _now()})
    else:
        row.update(value=value, by=by, source=source, status="open", at=_now())   # B157: re-deciding closes a reopen
    return _save(path, doc, res, f"decision {key}")


def tracker_waive(path: str, approver: str, reason: str, scope: str, subtasks: bool = False) -> Result:
    """The user declined the subtasks: tracker.subtasks_waived (MAN-018). The task's own ticket cannot be waived."""
    field, action = "subtasks_waived", "subtasks_waiver"
    res = Result("tracker-waive", inputs={"manifest": path, "field": field, "approver": approver})
    if _is_agent(approver):
        res.add("MAN-010", BLOCK, f"{approver!r} is an agent: only the user can decline subtasks")
        return res.finish()
    if not subtasks:
        res.add("REC-001", BLOCK, "the task's ticket cannot be waived, only its subtasks (--subtasks)",
                remediation="link the ticket with adlc tracker link, or create one on approval create_tracker_item")
        return res.finish()
    doc = _load(path)
    t = doc.setdefault("tracker", {})
    t[field] = {"action": action, "approver": approver, "approver_type": "human", "reason": reason, "scope": scope,
                "timestamp": _now()}
    return _save(path, doc, res, f"{field} by {approver}")


def limitation_add(path: str, lim_id: str, text: str | None = None, refs: list[str] | None = None,
                   follow_up: str | None = None, no_follow_up: str | None = None, by: str | None = None) -> Result:
    """Add a known limitation, or re-run with the same id to link its follow-up (MAN-019 needs one by FINAL_REPORT).
    `by`: the person who accepted it; a review may then pass with it as PASS_WITH_LIMITATIONS (B100)."""
    res = Result("limitation-add", inputs={"manifest": path, "id": lim_id})
    if by and (_is_agent(by) or os.environ.get("ADLC_SUBAGENT") == "1"):
        res.add("MAN-010", BLOCK, f"{by!r}: a person accepts a limitation, from their own terminal")
        return res.finish()
    doc = _load(path)
    items = doc.setdefault("known_limitations", [])
    rec = next((k for k in items if k.get("id") == lim_id), None)
    if rec is None:
        if not text:
            res.add("REC-001", BLOCK, f"new limitation {lim_id} needs --text")
            return res.finish()
        rec = {"id": lim_id}
        items.append(rec)
    for key, val in (("text", text), ("refs", refs), ("follow_up", follow_up), ("no_follow_up", no_follow_up),
                     ("accepted_by", by)):
        if val:
            rec[key] = val
    linked = rec.get("follow_up") or rec.get("no_follow_up")
    return _save(path, doc, res, f"{lim_id} recorded" + ("" if linked else "; it still needs a follow-up before FINAL_REPORT (MAN-019)"))


def as_built_record(path: str) -> Result:
    """Name the checkout's current commit so implementation may proceed after HEAD moved."""
    res = Result("as-built", inputs={"manifest": path})
    doc = _load(path)
    repos = (doc.get("scope") or {}).get("repositories") or []
    repo = next((r.get("path") for r in repos if isinstance(r, dict) and r.get("path")), "")
    if not repo or not Path(repo).is_dir():
        res.add("ASB-002", BLOCK, "the task has no repository checkout to record")
        return res.finish()
    from .gitio import head
    try:
        commit = head(repo)
    except (RuntimeError, OSError) as e:
        res.add("ASB-002", BLOCK, f"cannot read HEAD: {e}")
        return res.finish()
    out = Path(path).parent / "evidence" / "as-built.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    from .audit import append_or_restore, snapshot
    saved = snapshot([out])
    out.write_text(json.dumps({"commit": commit, "recorded_at": _now()}, indent=2) + "\n", encoding="utf-8")
    err = append_or_restore(path, "as-built", f"as-built commit {commit}", saved)
    if err:
        res.add("AUD-001", BLOCK, f"audit log could not be written: {err}")
        return res.finish()
    res.summary = f"as-built record names {commit}"
    res.inputs["commit"] = commit
    return res.finish()


def status(path: str, closed: bool = False) -> Result:
    """What the orchestrator reads before offering options, so it never offers a choice the workflow forbids.
    `closed`: no task is active and this is the most recent one (a just-finished task still answers `status`)."""
    res = Result("status", inputs={"manifest": path})
    with manifest_lock(path):
        doc = _load(path)
        from .task import plugin_off
        for w in (doc.get("workspace") or {}).get("worktrees") or []:     # B237: the task's own worktree
            off = plugin_off(w["path"]) if w.get("purpose") == "task" and not w.get("removed_at") \
                and w.get("path") and Path(w["path"]).is_dir() else ""
            if off:
                res.add("TSK-014", WARN, off)
        if not closed and doc.get("current_state") not in ("DONE",):
            from .task import overlapping_tasks
            for line in overlapping_tasks(doc, path):                  # I194
                res.add("TSK-015", WARN, f"another open task works on the same thing: {line}")
        tampered = manifest.manifest_tampered(path)
        if tampered:
            res.add("MAN-023", BLOCK, tampered, remediation="edit the task through adlc commands so the checksum is rewritten")
        elif not closed and doc.get("current_state") != "DONE" and settle_requests(doc):
            saved = _save(path, doc, Result("approval-expire", inputs={"manifest": path}), "approval request refused")
            if saved.status != "PASS":
                return saved
            doc = _load(path)
    if closed and doc.get("current_state") != "DONE":
        closed = False                    # B161: the newest task is still open; report it in full, not as "closed"
        res.add("STS-003", INFO, f"no active task; showing the most recent, {doc.get('task_id')} "
                f"(`adlc task activate --id {doc.get('task_id')}` makes it the default)")
    if closed or doc.get("current_state") == "DONE":
        wsp = doc.get("workspace") or {}
        open_trees = [w.get("path") for w in wsp.get("worktrees") or [] if not w.get("removed_at")]
        res.add("STS-002", INFO, f"{doc.get('task_id')}: {doc.get('task_type')} {doc.get('current_state')} {doc.get('outcome')}"
                f" (closed, no active task); report {doc.get('final_report_ref') or 'not recorded'}; open worktrees: "
                f"{', '.join(open_trees) or 'none'}" + ("; `adlc task close` records the report and removes them"
                                                      if open_trees or not doc.get('final_report_ref') else ""))
        return res.finish()
    ctx = manifest.Ctx(doc)
    src = doc.get("current_state")
    rep = doc.get("repair") or {}
    sdet, dev = rep.get("attempt_count", 0), rep.get("dev_attempt_count", 0)
    if src in ("WAITING_FOR_USER", "S_ESCALATE"):
        moves = [doc["resume_state"]] if doc.get("resume_state") else []
    else:
        moves = ctx.next_states(src or "")
    forced = [g for g in ctx.wf.get("forced_escalation", {}).get(src, []) if ctx.holds(g)[0]]
    unused = [a.get("action") for a in doc.get("approvals", []) if not a.get("consumed_by")]
    lines = [
        f"{doc.get('task_id')}: {doc.get('task_type')} {doc.get('risk_tier')} {doc.get('outcome')}",
        f"state {src}" + (f", resumes to {doc['resume_state']}" if doc.get("resume_state") else ""),
        f"repair attempts: SDET {sdet} used, {max(REPAIR_CAP - sdet, 0)} left; developer {dev} used, {max(REPAIR_CAP - dev, 0)} left",
        "legal moves: " + ("S_ESCALATE only (forced)" if forced else ", ".join(moves) or "none") + "; WAITING_FOR_USER any time",
        "open approvals: " + (", ".join(unused) or "none"),
        "open approval requests: " + (", ".join(
            f"{r.get('action')} {r.get('scope')}" for r in doc.get("approval_requests") or [] if r.get("status") == "open") or "none"),
    ]
    standing = [f"{','.join(a.get('gates') or [])} until {a.get('expires')}"
                for a in doc.get("approvals") or [] if a.get("action") == "standing"]
    if standing:
        lines.append("standing approvals: " + "; ".join(standing))
    out_to = {}
    from .exceptions import live
    for e in doc.get("exceptions") or []:
        if e.get("deferred_to") and not e.get("removed_at") and live(e, doc):
            out_to.setdefault(e["deferred_to"], []).append(e.get("gate"))
    for other, gs in out_to.items():
        lines.append(f"deferred to {other}: {', '.join(gs)} (it must pass them there)")
    here = manifest.deferred_to(path, str(doc.get("task_id") or ""))
    if here:
        lines.append("deferred here, must PASS before COMMIT_PR (DEF-001): " + "; ".join(
            f"{g} from {o} ({manifest._gate(doc, g) or 'not recorded'})" for o, g in here))
    rounds = {}
    for h in doc.get("state_history") or []:
        n = manifest.loop_rounds({**doc, "state_history": []}, h.get("from") or "", h.get("to") or "")
        if n:
            rounds[h["to"]] = rounds.get(h["to"], 0) + 1
    if rounds:
        lines.append("returns so far: " + ", ".join(f"{s} {n}" for s, n in rounds.items())
                     + f" (the {manifest.LOOP_STOP_ROUND}rd return needs a person's decision, LOOP-002)")
    if REPAIR_CAP - sdet <= 0 or REPAIR_CAP - dev <= 0:
        spent = "SDET" if REPAIR_CAP - sdet <= 0 else "developer"
        lines.append(f"do not offer another {spent} repair: the cap is 3 and no approval lifts it; S_ESCALATE is the way out")
    lines.append("gaps for the next move: " + ("; ".join(manifest.gaps(path)) or "none"))
    lines.append("`adlc manifest <m> --next` lists every precondition of each move")
    res.add("STS-001", INFO, "\n    ".join(lines))
    from . import brief
    res.add("STS-004", INFO, brief.facts(doc, path))
    handed = brief.handoff_text(path)
    if handed:
        res.add("HND-003", INFO, handed)
    return res.finish()


def exclude_add(path: str, pattern: str, approver: str, reason: str) -> Result:
    """I164: a review point can need a protected file changed (`/.adlc/` in .git/info/exclude, to keep ADLC files out
    of the PR). The guard refuses an agent's edit (GRD-004); this is the person's line for it, usable in an approval
    batch: it appends one pattern to the task repository's .git/info/exclude and records who decided it."""
    from .gitio import git
    res = Result("exclude-add", inputs={"manifest": path, "pattern": pattern, "approver": approver})
    if _is_agent(approver) or os.environ.get("ADLC_SUBAGENT") == "1":
        res.add("MAN-010", BLOCK, f"{approver!r}: a person changes the ignore rules, from their own terminal")
        return res.finish()
    pat = (pattern or "").strip()
    if not pat or "\n" in pattern or "\r" in pattern or pat.startswith("!") or not reason:
        res.add("REC-001", BLOCK, "one --pattern line (no negation) and a --reason")
        return res.finish()
    doc = _load(path)
    repos = [r.get("path") for r in (doc.get("scope") or {}).get("repositories") or [] if r.get("path")]
    if not repos:
        res.add("REC-001", BLOCK, "the task has no scope.repositories path")
        return res.finish()
    try:
        common = git(repos[0], "rev-parse", "--git-common-dir").strip()
    except RuntimeError as e:
        res.add("REC-001", BLOCK, f"not a git checkout: {e}")
        return res.finish()
    target = Path(common) if Path(common).is_absolute() else Path(repos[0]) / common
    target = target / "info" / "exclude"
    old = target.read_text(encoding="utf-8") if target.is_file() else ""
    doc.setdefault("approvals", []).append({"action": "ignore_file_edit", "approver": approver, "approver_type": "human",
                                            "reason": reason, "scope": f"{pat} in .git/info/exclude",
                                            "timestamp": _now()})
    saved = _save(path, doc, res, f"ignore rule {pat} by {approver}")       # the record first: no unrecorded edit
    if saved.status == "FAIL":
        return saved
    if pat in (ln.strip() for ln in old.splitlines()):
        saved.add("REC-002", INFO, f"{pat} is already in {target}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(old + ("" if not old or old.endswith("\n") else "\n") + pat + "\n", encoding="utf-8")
        saved.add("REC-002", INFO, f"added {pat} to {target}; records taken before this are stale (EVD-010)")
    return saved
