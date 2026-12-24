"""Task manifest checks and state-transition enforcement against core/workflow.yaml + the task-type template.

  MAN-001  manifest fails the JSON schema (templates/task-manifest.schema.json): every violation at once, each with its
           JSON path and the allowed values; the semantic checks below run only on a schema-valid manifest
  MAN-002  current_state is not a known state, or not on the task type's path
  MAN-003  repair counters (attempt_count / dev_attempt_count) disagree with attempt_history
  MAN-004  outcome SUCCESS while a recorded required gate is not PASS / NOT_APPLICABLE
  MAN-005  an exception/approval record lacks approver, reason, scope or timestamp
  MAN-006..009  linked changes across repositories (see core/workflow.yaml linked_changes)
  MAN-010  an approval or exception was granted by an agent (the model cannot approve for itself)
  MAN-011  a reviewer is also an author of the change, or both reviews ran in the same context
  MAN-012  a gate the template requires is missing or not PASS / NOT_APPLICABLE (and has no exception)
  MAN-013  task_type unknown, or risk_tier lower than the template's
  MAN-014  at COMMIT_PR: a defect caused by the change is still open, or a pre-existing one is neither raised (bug key)
           nor deferred with a reason
  MAN-015  a gate in the template's `no_silent_na` is NOT_APPLICABLE without an attributed exception
  MAN-016  WARN: the task started on another ADLC Framework version than the one running now (read CHANGELOG.md between
           the two before the next transition; the task keeps its records)
  MAN-017  tracker ticket: a move past INPUT_VALIDATION without a confirmed GitHub issue / Jira key. The ticket cannot be
           waived (a waiver on a task started before 1.8.0 still counts); a ticket recorded closed, or, from 1.8.0,
           with no recorded state (`adlc tracker state`)
           (core/workflow.yaml tracker_guard); a key that does not fit its system; created_by_adlc without a
           create_tracker_item approval; both a key and a waiver; a posted closure comment without tracker_comment approval;
           pr.title not prefixed `<KEY>: ` (and leaving PR_CLOSEOUT without a recorded pr.title)
  MAN-018  subtasks under the ticket: past GITHUB_PLANNING without one subtask per kind the template lists (unless
           waived); a subtask key that does not fit the system; created_by_adlc without create_tracker_subtasks;
           a posted closure comment without tracker_comment; DONE while a subtask closure is neither posted nor declined
  MAN-019  reaching FINAL_REPORT with a waived finding (known limitation, gate exception) that has no follow-up link or
           accepted reason; a test suite no CI workflow runs (ci-coverage CIC-001) is refused on the same move
  MAN-020  at COMMIT_PR a bound deterministic gate is PASS but inputs_hash does not match the fields it reads now,
           or checked_at_commit is not the branch head; the staged change differs from the task worktree (MAN-022);
           leaving COMMIT_PR for PR_CLOSEOUT, dco or branch_scope was not checked at the branch head;
           a tree-reading gate (build, unit_tests, diff_coverage,
           deterministic_validation, coding_standards, robustness, requirement_fit, test_integrity,
           migration_pairing, dependency_security, secrets, change_scope) is PASS but was not checked at that head
  TRN-001  transition is not an edge of the (template-projected) state machine
  TRN-002  entry, edge or exit guard not satisfied
  TRN-003  forced escalation: a repair cap reached, or application/security/specification issue
  TRN-004  leaving a state on the main line while a gate that state owns (and a later entry guard needs) is not met:
           checked when its own state ends, not states later (e.g. plan_readiness leaving IMPLEMENTATION_PLAN)
  TRN-005  SYSTEM_TEST_EXECUTION -> FAILURE_TRIAGE while full_regression is PASS: no PASS->FAIL to triage
  TRN-006  moving into repair (QUALITY_GATE -> IMPLEMENTATION, SYSTEM_TEST_EXECUTION -> FAILURE_TRIAGE) while
           full_regression is FAIL without the user's one `regression_fix` approval: ask once - fix, or raise a bug and
           defer (`adlc regression-decision --fix | --defer --bug <KEY>`); the move consumes the approval
Entering FAILURE_TRIAGE clears repair.classification: each triage classifies its own failure.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .exceptions import live as exception_live
from .result import BLOCK, INFO, WARN, Finding, Result

CORE = Path(__file__).resolve().parents[2]
WORKFLOW = CORE / "core" / "workflow.yaml"
TEMPLATES = CORE / "core" / "workflows"
GATES = CORE / "core" / "quality-gates.yaml"
SCHEMA = CORE / "templates" / "task-manifest.schema.json"
APPROVAL_FIELDS = ("approver", "reason", "scope", "timestamp")
TIERS = ["L0", "L1", "L2", "L3"]
DEFAULT_TYPE = "test-automation"     # manifests from the SDET assistant era carry no task_type
NEVER_WAIVABLE = {"secrets", "requirement_clarity", "requirement_fit"}
# B105: what `task new --inherit` may carry from another task. A person's base-branch and worktree choice hold for a
# task in the same checkout; a gate, budget or tracker decision was made for the other task's work and does not.
INHERITABLE_APPROVALS = {"base_branch", "worktree_exception"}
INHERITABLE_GATES = {"worktree"}


def foreign(rec: dict) -> bool:
    """A record copied from another task that does not carry over (B105): honoured nowhere in this task."""
    if not rec.get("inherited_from"):
        return False
    if rec.get("gate"):
        return rec.get("gate") not in INHERITABLE_GATES
    return rec.get("action") not in INHERITABLE_APPROVALS
GUARD_WAIVABLE = {"full_regression", "deterministic_validation"}   # an entry guard accepts an attributed whole-gate exception
WAIVER_NEEDS_PASS = {"deterministic_validation": "secrets"}   # ...only while this gate PASSes (secrets is never waivable)
TRACKER_KEY = {
    "github": re.compile(r"^([\w.-]+/[\w.-]+)?#\d+$"),       # owner/repo#12, or #12 on the primary upstream repo
    "jira": re.compile(r"^[A-Z][A-Z0-9]+-\d+$"),             # INJIVER-1386
}
GITHUB_ITEM_URL = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/(\d+)", re.I)
JIRA_ITEM_URL = re.compile(r"/browse/([A-Z][A-Z0-9]+-\d+)\b")


TICKET_REQUIRED = "1.8.0"          # a task started on this version or later cannot waive its ticket


REOPEN_FIX = ("yes -> the person runs adlc approval add --for reopen_tracker_item --scope <key>, reopen it (gh issue reopen / "
              "Jira transition), then adlc tracker state --state open. No -> link another ticket, or create one on "
              "approval create_tracker_item")


def ticket_waived(doc: dict) -> bool:
    """Only a task that started before 1.8.0 may still run on a waived ticket; subtasks are waived separately."""
    from .version import started_before
    return bool((doc.get("tracker") or {}).get("waived")) and started_before(doc, TICKET_REQUIRED)


def tracker_identity(url: str = "", key: str = "", system: str = "") -> tuple[str, str]:
    """(system, key) for a tracker link (B151). A GitHub issue / PR URL gives `owner/repo#N`; a Jira /browse/ URL or a
    PROJ-123 key gives jira. A bare `1384` or `#1384` with a GitHub URL takes the URL's repository. An explicit
    system wins; "" when nothing says which."""
    key, url, system = (key or "").strip(), (url or "").strip(), (system or "").strip().lower()
    gh, jira = GITHUB_ITEM_URL.search(url), JIRA_ITEM_URL.search(url)
    if not system:
        system = "github" if gh or re.fullmatch(r"([\w.-]+/[\w.-]+)?#\d+", key) else \
                 "jira" if jira or TRACKER_KEY["jira"].match(key) else ""
    if system == "github":
        bare = re.fullmatch(r"#?(\d+)", key)
        if gh and (not key or (bare and bare.group(1) == gh.group(2))):
            key = f"{gh.group(1)}#{gh.group(2)}"
        elif bare:
            key = f"#{bare.group(1)}"
    elif system == "jira" and not key and jira:
        key = jira.group(1)
    return system, key


def _get(doc: dict, path: str):
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _gate(doc: dict, name: str):
    for g in doc.get("gates", []):
        if g.get("gate") == name:
            return g.get("status")
    return None


def load_workflow(path: Path = WORKFLOW) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_template(task_type: str | None) -> dict | None:
    p = TEMPLATES / f"{task_type or DEFAULT_TYPE}.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) if p.is_file() else None


def gate_states() -> dict[str, str]:
    spec = yaml.safe_load(GATES.read_text(encoding="utf-8"))["gates"]
    return {name: g.get("state", "") for name, g in spec.items()}


def agent_names() -> set[str]:
    names = {"orchestrator", "assistant", "agent", "ai", "claude", "cursor", "model"}
    for p in (CORE / "agents").rglob("*.md"):
        m = re.search(r"^name:\s*(\S+)", p.read_text(encoding="utf-8"), re.M)
        if m:
            names.add(m.group(1).lower())
    return names


class Ctx:
    """Everything a guard needs: the manifest, the workflow and the template's path."""

    def __init__(self, doc: dict):
        self.doc = doc
        self.wf = load_workflow()
        self.tpl = load_template(doc.get("task_type")) or {}
        self.order = list(self.wf["states"])
        self.path = self.tpl.get("path") or self.order
        self.gate_state = gate_states()

    def idx(self, s: str) -> int:
        return self.order.index(s) if s in self.order else -1

    def forward(self, s: str) -> str | None:
        """The main-line successor: states are declared in main-line order in core/workflow.yaml."""
        i = self.idx(s)
        return self.order[i + 1] if 0 <= i < len(self.order) - 1 else None

    def default_next(self, src: str) -> str | None:
        """The happy-path move. FAILURE_TRIAGE is a side move and needs --note."""
        legal = self.next_states(src)
        if src in self.path:
            for n in self.path[self.path.index(src) + 1:]:
                if n in legal and n != "FAILURE_TRIAGE":
                    return n
        rest = [n for n in legal if n != "FAILURE_TRIAGE"]
        return rest[0] if rest else (legal[0] if legal else None)

    def next_states(self, src: str) -> list[str]:
        """Template projection: edges into skipped states collapse forward; skipped loop-backs are dropped."""
        out = []
        for n in self.wf["states"].get(src, {}).get("next", []):
            if n not in self.path and self.idx(n) < self.idx(src):
                continue
            while n and n not in self.path:
                n = self.forward(n)
            if n and n not in out:
                out.append(n)
        return out

    def entry_guards(self, state: str) -> list[dict]:
        return self.wf.get("entry_guards", {}).get(state, []) + self.tpl.get("entry_guards", {}).get(state, [])

    def holds(self, guard: dict) -> tuple[bool, str]:
        doc = self.doc
        if "all_of" in guard:
            bad = [why for ok, why in (self.holds(g) for g in guard["all_of"]) if not ok]
            return not bad, "; ".join(bad)
        if "any_of" in guard:
            results = [self.holds(g) for g in guard["any_of"]]
            return any(ok for ok, _ in results), "none of: " + " | ".join(why for _, why in results)
        if "approval" in guard:
            # An approval authorises one guarded move; once a transition used it, it is consumed.
            # A for_later allow lasts until the task session resets, and only for that session.
            action = guard["approval"]
            obj = _guard_object(doc, guard)
            ok = any(_approval_live(doc, a, action, obj) for a in doc.get("approvals", []))
            if ok:
                return True, f"approval '{action}' recorded with {', '.join(APPROVAL_FIELDS)}"
            if any(r.get("action") == action and r.get("status") == "refused"
                   for r in doc.get("approval_requests") or []):
                return False, f"approval '{action}' was refused"
            return False, f"approval '{action}' recorded with {', '.join(APPROVAL_FIELDS)}"
        gate = guard.get("gate") or (guard["path"].split(".", 1)[1] if guard.get("path", "").startswith("reviews.") else "")
        owner = self.gate_state.get(gate)
        if owner and owner not in self.path and gate not in (self.tpl.get("required_gates") or []):
            return True, ""                  # off this path, unless the template still requires the gate
        if gate in self.tpl.get("not_applicable_gates", {}) and gate not in self.tpl.get("required_gates", []) \
                and gate not in NEVER_WAIVABLE:
            return True, ""                  # the template states why this type has nothing for the gate to measure
        if gate in ("build", "unit_tests", "component_tests", "full_regression", "fresh_context_review"):
            from . import comment_only
            if comment_only.applies(doc):
                return True, ""              # I185: every changed file is comments only; nothing for it to measure
        if "gate" in guard and gate in GUARD_WAIVABLE and any(
                e.get("gate") == gate and not e.get("test_ids") and not e.get("removed_at") and not foreign(e)
                and all(e.get(k) for k in APPROVAL_FIELDS) and exception_live(e, self.doc)
                and (gate == "full_regression" or e.get("follow_up") or e.get("no_follow_up"))
                for e in self.doc.get("exceptions") or []):
            need = WAIVER_NEEDS_PASS.get(gate)
            if not need or _gate(doc, need) == "PASS":
                return True, ""              # an attributed waiver of the whole gate (regression-decision --waive)
            return False, f"exception on {gate} needs gate {need} PASS (actual {_gate(doc, need)!r}); {need} is never waived"
        actual = _gate(doc, guard["gate"]) if "gate" in guard else _get(doc, guard["path"])
        label = f"gate {guard['gate']}" if "gate" in guard else guard["path"]
        for op, want in guard.items():
            if op in ("gate", "path"):
                continue
            if op == "eq":
                ok = actual == want
            elif op == "ne":
                ok = actual != want and actual is not None
            elif op == "in":
                ok = actual in want
            elif op in ("lt", "gte"):
                ok = isinstance(actual, (int, float)) and (actual < want if op == "lt" else actual >= want)
            else:
                return False, f"unknown guard operator {op}"
            if not ok:
                return False, f"{label} {op} {want!r} (actual {actual!r})"
        return True, ""


def _json_path(parts) -> str:
    return "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in parts)


def schema_errors(doc) -> list[str] | None:
    """Every schema violation as '<JSON path>: <message>' (sorted by path), or None when jsonschema is not installed.
    A anyOf/oneOf failure lists its branches' own errors, and an enum names its allowed values."""
    try:
        import jsonschema
    except ImportError:
        return None
    out = []
    for err in jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8"))).iter_errors(doc):
        msg = err.message
        if err.validator == "enum":
            msg = f"{err.instance!r} is not one of {', '.join(map(str, err.validator_value))}"
        subs = sorted({f"{_json_path(e.absolute_path)}: {e.message}" for e in err.context or []})
        out.append(f"{_json_path(err.absolute_path)}: {msg}" + (f" ({'; '.join(subs[:4])})" if subs else ""))
    return sorted(out)


def _gate_body(entry: dict, version: bool = False) -> dict:
    keys = ["gate", "status", "rationale", "recorded_by", "checked_at_commit", "inputs_hash"]
    body = {k: entry.get(k) for k in keys}
    if version:
        body["checker_version"] = entry.get("checker_version") or ""
    return body


def _sha256(body: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def gate_digest(entry: dict) -> str:
    """Hash of the fields a command records. checker_version is not included, so a 1.3 reader still matches."""
    return _sha256(_gate_body(entry))


def checker_seal(entry: dict) -> str:
    """Binds checker_version to those same fields. An older rewrite or a hand edit will not match."""
    return _sha256(_gate_body(entry, version=True))


def check(manifest_path: str) -> Result:
    res = Result("manifest", inputs={"manifest": manifest_path})
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Result.not_run("manifest", f"cannot read {manifest_path}: {e}")
    errors = schema_errors(doc)
    if errors is None:
        res.inputs["schema"] = "jsonschema not installed; schema check skipped"
    elif errors:
        for e in errors:
            res.add("MAN-001", BLOCK, e)
        res.inputs["schema_invalid"] = True
    try:
        _semantic(doc, res)
    except (AttributeError, TypeError, KeyError) as e:
        if not errors:
            raise
        res.add("MAN-001", BLOCK, f"semantic checks stopped on the schema violations above ({type(e).__name__}: {e}); "
                "fix them all, then re-run")
    return res.finish()


def _semantic(doc: dict, res: Result) -> None:
    ctx = Ctx(doc)
    res.inputs["task_type"] = doc.get("task_type") or DEFAULT_TYPE
    if not ctx.tpl:
        res.add("MAN-013", BLOCK, f"unknown task_type {doc.get('task_type')!r} (core/workflows/)")
    elif doc.get("risk_tier") in TIERS and TIERS.index(doc["risk_tier"]) < TIERS.index(ctx.tpl.get("risk_tier", "L0")):
        res.add("MAN-013", BLOCK, f"risk_tier {doc['risk_tier']} is below the {res.inputs['task_type']} template's "
                                  f"{ctx.tpl['risk_tier']} (a tier can be raised, never lowered)")
    cur = doc.get("current_state")
    if cur not in set(ctx.wf["states"]) | set(ctx.wf["special_states"]):
        res.add("MAN-002", BLOCK, f"unknown current_state {cur!r}")
    elif cur in ctx.wf["states"] and cur not in ctx.path:
        res.add("MAN-002", BLOCK, f"current_state {cur} is not on the {res.inputs['task_type']} path")
    rep = doc.get("repair", {})
    hist = rep.get("attempt_history", [])
    for key, track in (("attempt_count", "sdet"), ("dev_attempt_count", "dev")):
        n = sum(1 for h in hist if h.get("track", "sdet") == track)
        if rep.get(key, 0) != n:
            res.add("MAN-003", BLOCK, f"repair.{key}={rep.get(key, 0)} but {n} {track} attempt(s) recorded")
    for gate in doc.get("gates") or []:
        if not isinstance(gate, dict):
            continue
        recorded = gate.get("entry_hash")
        if gate.get("recorded_by") == "command" or recorded:
            if recorded != gate_digest(gate):
                res.add("MAN-021", BLOCK, f"gate {gate.get('gate')} was edited after it was recorded",
                        remediation="re-run the command that records it; do not edit the gate JSON")
    if doc.get("outcome") == "SUCCESS":
        for g in doc.get("gates", []):
            if g.get("required", True) and g.get("status") not in ("PASS", "NOT_APPLICABLE", "WAIVED"):
                res.add("MAN-004", BLOCK, f"outcome SUCCESS but gate {g.get('gate')} is {g.get('status')}")
        _required_gates(ctx, res)
    agents = agent_names()
    for rec in doc.get("approvals", []) + doc.get("exceptions", []):
        missing = [k for k in APPROVAL_FIELDS if not rec.get(k)]
        if missing:
            in_exc = rec in doc.get("exceptions", [])
            res.add("MAN-005", BLOCK, f"{'exception' if in_exc else 'approval'} for {rec.get('action', '?')}"
                                      f"{' on ' + str(rec.get('gate')) if in_exc and rec.get('gate') else ''} "
                                      f"missing {', '.join(missing)}",
                    remediation=f"the person retires the incomplete record: adlc approval remove --for "
                                f"{rec.get('action', '?')} --approver <person> --reason <why>; then re-record it with "
                                "every field if it is still needed")
        who = str(rec.get("approver", "")).lower()
        if rec.get("approver_type") == "agent" or who in agents or who.startswith("agent:"):
            res.add("MAN-010", BLOCK, f"{rec.get('action', '?')} approved by {rec.get('approver')!r}: "
                                      "approvals come from a human, never from an agent")
    _independence(doc, res)
    _check_linked(doc, res)
    _tracker(doc, res, agents)
    _version_drift(doc, res)
    _foreign_records(doc, res)
    from . import slices
    slices.enforce(doc, res)


def _tracker(doc: dict, res: Result, agents: set[str]) -> None:
    """The tracker block itself; whether one is needed yet is the tracker_guard in transition()."""
    t = doc.get("tracker") or {}
    key, system, waived = t.get("key"), t.get("system"), t.get("waived")
    if key and waived:
        res.add("MAN-017", BLOCK, f"tracker has both key {key} and a waiver: keep the one that is true")
    if waived and not ticket_waived(doc):
        res.add("MAN-017", BLOCK, "the task's ticket cannot be waived, only its subtasks",
                remediation="link the GitHub issue / Jira item, or create one on approval create_tracker_item, then "
                            "adlc tracker link")
    if key:
        if system not in TRACKER_KEY:
            res.add("MAN-017", BLOCK, f"tracker.key {key} without tracker.system github|jira",
                    remediation="adlc tracker link --key <key> --url <issue url> [--system github|jira] "
                                "--approver <the person>")
        elif not TRACKER_KEY[system].match(key):
            res.add("MAN-017", BLOCK, f"tracker.key {key!r} is not a {system} key "
                                      f"({'owner/repo#N or #N' if system == 'github' else 'PROJ-123'})")
        who = str(t.get("confirmed_by", "")).lower()
        if who and (who in agents or who.startswith("agent:")):
            res.add("MAN-010", BLOCK, f"tracker {key} confirmed by {t['confirmed_by']!r}: the user confirms the link")
    approved = {a.get("action") for a in doc.get("approvals", []) if all(a.get(k) for k in APPROVAL_FIELDS)}
    if t.get("created_by_adlc") and "create_tracker_item" not in approved:
        res.add("MAN-017", BLOCK, f"tracker {key or '?'} created by ADLC Framework without an approval create_tracker_item",
                remediation="show the draft (system, project, type, title, body) and record the user's approval first")
    title = (doc.get("pr") or {}).get("title")
    if title and key and not title_has_key(title, key):
        res.add("MAN-017", BLOCK, pr_title_problem(doc, title), remediation=f"gh pr edit <n> --title \"{key}: <summary>\"")
    if (t.get("closure") or {}).get("status") == "posted" and "tracker_comment" not in approved:
        res.add("MAN-017", BLOCK, "closure comment posted without an approval tracker_comment")
    for label, rec in (("tracker", waived), ("subtasks", t.get("subtasks_waived"))):
        if not rec:
            continue
        missing = [k for k in APPROVAL_FIELDS if not rec.get(k)]
        if missing:
            res.add("MAN-005", BLOCK, f"{label} waiver missing {', '.join(missing)}")
        who = str(rec.get("approver", "")).lower()
        if rec.get("approver_type") == "agent" or who in agents or who.startswith("agent:"):
            res.add("MAN-010", BLOCK, f"{label} waived by {rec.get('approver')!r}: only the user can decline it")
    for s in t.get("subtasks") or []:
        sk = s.get("key", "")
        if system in TRACKER_KEY and not TRACKER_KEY[system].match(sk):
            res.add("MAN-018", BLOCK, f"subtask {s.get('kind', '?')} key {sk!r} is not a {system} key like the ticket's")
        if s.get("created_by_adlc") and "create_tracker_subtasks" not in approved:
            res.add("MAN-018", BLOCK, f"subtask {sk} created by ADLC Framework without an approval create_tracker_subtasks",
                    remediation="show the drafted subtasks and record the user's approval first")
        if (s.get("closure") or {}).get("status") == "posted" and "tracker_comment" not in approved:
            res.add("MAN-018", BLOCK, f"closure comment on subtask {sk} posted without an approval tracker_comment")


def subtask_kinds(ctx: Ctx) -> list[str]:
    return list(ctx.tpl.get("subtasks", ctx.wf.get("subtask_kinds", [])))


def _subtask_guard(ctx: Ctx, src: str | None, to_state: str, res: Result) -> None:
    """Past GITHUB_PLANNING: one subtask per kind; at DONE: every subtask closed with a comment or declined."""
    t = ctx.doc.get("tracker") or {}
    if ticket_waived(ctx.doc) or to_state not in ctx.wf["states"]:
        return
    subs = t.get("subtasks") or []
    if "GITHUB_PLANNING" in ctx.path and ctx.idx(to_state) > ctx.idx("GITHUB_PLANNING") and not t.get("subtasks_waived"):
        missing = [k for k in subtask_kinds(ctx) if not any(s.get("kind") == k and s.get("key") for s in subs)]
        if str(t.get("issue_type") or "").lower() in ("sub-task", "subtask") and not t.get("parent"):
            res.add("MAN-018", BLOCK, f"tracker.key {t.get('key') or '?'} is a Jira Sub-task and cannot own subtasks",
                    remediation="set tracker.parent to the parent issue, or `adlc tracker waive --subtasks`")
        if missing:
            res.add("MAN-018", BLOCK, f"no subtask under {t.get('key') or 'the ticket'} for: {', '.join(missing)} "
                                      f"({to_state} from {src})",
                    remediation="GITHUB_PLANNING: link existing subtasks, or draft them (templates/subtask-template.md) and "
                                "create them on approval create_tracker_subtasks; or, on the person's yes, "
                                "`adlc tracker waive --subtasks --approver <person> --reason <r>`")
    if src == "FINAL_REPORT" and to_state == "DONE":
        for s in subs:
            if (s.get("closure") or {}).get("status") not in ("posted", "declined"):
                res.add("MAN-018", BLOCK, f"subtask {s.get('key', '?')} ({s.get('kind', '?')}) has no closure comment: "
                                          "post it on approval tracker_comment, or record that the user declined it")


def title_has_key(title: str, key: str) -> bool:
    """PR title prefix `<KEY>: summary` (mosip/pre-registration#1089). A GitHub key may be written as `#N`."""
    m = re.fullmatch(r"(?:[\w.-]+/[\w.-]+)?#(\d+)", key.strip())
    forms = [re.escape(key.strip())] + ([rf"#{m.group(1)}"] if m else [])
    return bool(re.match(rf"\s*(?:{'|'.join(forms)})\s*:", title or ""))


def pr_title_problem(doc: dict, title: str | None) -> str:
    """'' when the title is fine (or an old task's ticket was waived); otherwise what is wrong."""
    t = doc.get("tracker") or {}
    if ticket_waived(doc) or not t.get("key"):
        return "" if ticket_waived(doc) else "no tracker.key yet (INPUT_VALIDATION)"
    if not title:
        return f"no PR title: pass --title \"{t['key']}: <summary>\""
    if not title_has_key(title, t["key"]):
        return f"PR title {title[:60]!r} must start with the tracker key: \"{t['key']}: <summary>\""
    return ""


def commit_subject_problem(doc: dict, subject: str | None) -> str:
    """'' when the commit subject is `<KEY>: <summary>` like the PR title (or an old task's ticket was waived)."""
    t = doc.get("tracker") or {}
    if ticket_waived(doc) or not t.get("key"):
        return "" if ticket_waived(doc) else "no tracker.key yet (INPUT_VALIDATION)"
    if subject is None:
        return f"the commit message cannot be read: it must start with \"{t['key']}: <summary>\""
    if not title_has_key(subject, t["key"]):
        return f"commit subject {subject[:60]!r} must start with the tracker key: \"{t['key']}: <summary>\""
    return ""


def pr_body_problem(doc: dict, body: str | None) -> str:
    """'' when the PR body links the ticket (its URL or key, e.g. `Closes #185` / `Refs INJIVER-1386`) or it was waived."""
    from .branch import key_pattern
    t = doc.get("tracker") or {}
    if ticket_waived(doc) or not t.get("key"):
        return "" if ticket_waived(doc) else "no tracker.key yet (INPUT_VALIDATION)"
    if body is None:
        return f"no PR body: pass --body / --body-file that links {t['key']} (templates/pr-template.md)"
    if not ((t.get("url") and t["url"] in body) or key_pattern(t["key"]).search(body)):
        return f"PR body does not link the ticket: add `Closes {t.get('url') or t['key']}` (or Refs)"
    waived = _waived_suite_gates(doc)
    missing = [g for g in waived if g not in body]
    if missing:
        return f"PR body must disclose waived {', '.join(missing)} (S33)"
    return ""


def _waived_suite_gates(doc: dict) -> list[str]:
    names = []
    for rec in (doc.get("exceptions") or []) + [a for a in doc.get("approvals") or [] if a.get("action") == "gate_exception"]:
        if rec.get("removed_at") or foreign(rec) or not exception_live(rec, doc):
            continue
        gate = rec.get("gate")
        if gate in ("system_tests", "full_regression") and gate not in names:
            names.append(gate)
    for g in doc.get("gates") or []:
        if g.get("status") == "WAIVED" and g.get("gate") in ("system_tests", "full_regression") and g["gate"] not in names:
            names.append(g["gate"])
    return names


def waivers_without_follow_up(doc: dict) -> list[str]:
    """token_budget is a decision to keep spending, not a finding that ships: nothing to follow up."""
    out = [k.get("id", "?") for k in doc.get("known_limitations") or [] if not (k.get("follow_up") or k.get("no_follow_up"))]
    for rec in (doc.get("exceptions") or []) + [a for a in doc.get("approvals", []) if a.get("action") == "gate_exception"]:
        if rec.get("removed_at") or foreign(rec) or not exception_live(rec, doc):
            continue
        if rec.get("gate") != "token_budget" and not (rec.get("follow_up") or rec.get("no_follow_up")):
            out.append(f"exception on {rec.get('gate') or rec.get('action', '?')}")
    return out


def _before_final_report(ctx: Ctx, manifest_path: str, to_state: str, res: Result) -> None:
    if to_state not in ctx.wf["states"] or ctx.idx(to_state) < ctx.idx("FINAL_REPORT"):
        return
    for item in waivers_without_follow_up(ctx.doc):
        res.add("MAN-019", BLOCK, f"{item} has no follow-up: link a ticket or task (`adlc limitation add --id <id> --follow-up "
                                  "<key>`; a new ticket on approval create_tracker_item), or record no_follow_up with the reason the user accepted")
    if to_state == "FINAL_REPORT" and "IMPLEMENTATION" in ctx.path:
        from . import ci_coverage
        for f in ci_coverage.run(manifest_path).findings:
            if f.severity == BLOCK and not f.approved_by:
                res.add(f.rule_id, BLOCK, f.message, remediation=f.remediation)


def _threat_review(ctx: Ctx, manifest_path: str, to_state: str, res: Result) -> None:
    """Untrusted input: a security-engineer threat review before tests and code exist, not after the repair cap."""
    if not (ctx.doc.get("requirements") or {}).get("untrusted_input") or to_state not in ctx.wf["states"]:
        return
    first = next((s for s in ("TESTCASE_DESIGN", "IMPLEMENTATION_PLAN", "IMPLEMENTATION") if s in ctx.path), None)
    if first and ctx.idx(to_state) >= ctx.idx(first):
        from . import packets
        packets.require_threat_review(manifest_path, ctx.doc, res, to_state)


def _guard_text(g: dict) -> str:
    if "all_of" in g:
        return " and ".join(_guard_text(x) for x in g["all_of"])
    if "any_of" in g:
        return "one of (" + " | ".join(_guard_text(x) for x in g["any_of"]) + ")"
    if "approval" in g:
        return f"approval {g['approval']}"
    name = f"gate {g['gate']}" if "gate" in g else g.get("path", "?")
    return " ".join(f"{name} {op} {val!r}" for op, val in g.items() if op not in ("gate", "path"))


def _producer(g: dict) -> str:
    """I73: who records a review gate, so `--next` answers it without reading ADLC Framework's source."""
    if "gate" not in g:
        return ""
    try:
        spec = (yaml.safe_load(GATES.read_text(encoding="utf-8")).get("gates") or {}).get(g["gate"]) or {}
    except (OSError, yaml.YAMLError):
        return ""
    if "review" not in str(spec.get("enforced_by") or "") or not spec.get("agent"):
        return ""
    appr = [r.split()[1] for r in spec.get("requires") or [] if str(r).startswith("approval ") and len(str(r).split()) > 1]
    first = f"after the person's approval `{appr[0]}`, " if appr else ""
    return f" ({first}{spec['agent']} records it: adlc review record --review {g['gate']} --result PASS --reviewer <context_id>)"


def _approval_hint(g: dict) -> str:
    """I78: the command a missing approval guard needs (run by the agent after the person's yes; APR-003)."""
    if "approval" not in g:
        return ""
    extra = {"base_branch": ' --scope "<upstream>/<branch>" (or "existing PR owner/repo#N")'}.get(g["approval"], " --scope <what>")
    return (f" (after the person's yes: adlc approval add --for {g['approval']}{extra} --approver <person> "
            "--reason <r>)")


def next_report(manifest_path: str) -> Result:
    """`--next`: every legal move and every precondition with its current state, so a move is prepared, not tried."""
    res = Result("manifest-next", inputs={"manifest": manifest_path})
    doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    ctx = Ctx(doc)
    src = doc.get("current_state")
    base = check(manifest_path)
    known = {(f.rule_id, f.message) for f in base.findings}
    for f in base.findings:
        if f.severity == BLOCK and not f.approved_by:
            res.add("NXT-002", WARN, f"the manifest itself, fix first: {f.rule_id} {f.message}")
    waiting = src in ("WAITING_FOR_USER", "S_ESCALATE")
    moves = ([doc["resume_state"]] if doc.get("resume_state") else []) if waiting else ctx.next_states(src or "")
    if not waiting:
        forced = [g for g in ctx.wf.get("forced_escalation", {}).get(src, []) if ctx.holds(g)[0]]
        if forced:
            res.add("NXT-003", WARN, f"forced escalation in {src}: only S_ESCALATE is legal ({_guard_text(forced[0])})")
            moves = []
    from . import packets
    ready = []
    for to in moves:
        guards = ctx.entry_guards(to) if waiting else _guards_for(ctx, src, to)
        lines = [f"ok  {_guard_text(g)}" if ctx.holds(g)[0] else f"NOT {_guard_text(g)}{_producer(g)}{_approval_hint(g)}"
                 for g in guards]
        if ctx.wf.get("tracker_guard") and ctx.idx(to) > ctx.idx(ctx.wf.get("tracker_guard_after", "INPUT_VALIDATION")):
            lines.append(f"{'ok ' if ctx.holds(ctx.wf['tracker_guard'])[0] else 'NOT'} tracker ticket linked and confirmed")
        need = packets.PACKET_FOR.get(to)
        if need:
            lines.append(f"{'ok ' if packets.packet_path(manifest_path, need).is_file() else 'NOT'} packets/{need}.md")
        t = transition(manifest_path, to)
        fresh = [f for f in t.findings if f.severity == BLOCK and not f.approved_by and (f.rule_id, f.message) not in known]
        # I78: say how to clear it, so the orchestrator does not read ADLC Framework's source for the command
        lines += [f"NOT {f.rule_id}: {f.message}" + (f" -> {f.remediation}" if f.remediation else "")
                  for f in fresh if f.rule_id != "TRN-002" and not f.message.startswith("no tracker")]
        verdict = "READY" if not fresh else "not ready"
        if not fresh:
            ready.append(to)
        default = ctx.default_next(src or "")
        mark = " default" if to == default else ""
        res.add("NXT-001", INFO, f"{src} -> {to}: {verdict}{mark}" + "".join(f"\n      {x}" for x in lines))
        if to == "COMMIT_PR":
            res.add("NXT-006", INFO, COMMIT_LINE)
    default = ctx.default_next(src or "")
    if default and default in ready:
        ready.remove(default)
        ready.insert(0, default)
    debt = [g.get("gate") for g in doc.get("gates") or [] if g.get("status") not in ("PASS", "NOT_APPLICABLE", "WAIVED")]
    if debt:
        res.add("NXT-005", INFO, "gate debt: " + ", ".join(debt[:12]))
    res.add("NXT-004", INFO, "always legal: WAITING_FOR_USER (needs resume_state), S_ESCALATE; default next: "
            f"{default or 'none'}; ready now: " + (", ".join(ready) or "none"))
    res.inputs["ready"] = ready
    return res.finish()


def _tracker_guard(ctx: Ctx, src: str | None, to_state: str, res: Result) -> None:
    """No design or code without a ticket: every move into a state after `tracker_guard_after` (any template)."""
    guard, after = ctx.wf.get("tracker_guard"), ctx.wf.get("tracker_guard_after", "INPUT_VALIDATION")
    if not guard or to_state not in ctx.wf["states"] or ctx.idx(to_state) <= ctx.idx(after):
        return
    ok, why = ctx.holds(guard)
    if not ok:
        res.add("MAN-017", BLOCK, f"no tracker ticket for {to_state} (from {src}): {why}",
                remediation="INPUT_VALIDATION: find the GitHub issue / Jira item (request, branch, commits, search) and "
                            "have the user confirm it; else ask GitHub or Jira, draft it, create it on approval "
                            "create_tracker_item. The ticket cannot be waived, only its subtasks")
        return
    t = ctx.doc.get("tracker") or {}
    if ticket_waived(ctx.doc) or ctx.idx(to_state) > ctx.idx("COMMIT_PR"):       # a merged PR may close the ticket
        return
    from .version import started_on
    state, key = t.get("state"), t.get("key")
    if state == "closed":
        res.add("MAN-017", BLOCK, f"ticket {key} is closed: ask the person whether to reopen it", remediation=REOPEN_FIX)
    elif state != "open" and started_on(ctx.doc, TICKET_REQUIRED):
        res.add("MAN-017", BLOCK, f"it is not recorded whether ticket {key} is open or closed",
                remediation="adlc tracker state (reads a GitHub issue itself; for Jira add --state open|closed, closed when "
                            "its status category is Done)")


def _over_budget(manifest_path: str, doc: dict, res: Result) -> None:
    """A recorded usage report that is over per_task blocks the next real transition until the user decides."""
    path = Path(manifest_path).parent / "usage.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    budget, overall = data.get("budget"), data.get("overall")
    if not isinstance(budget, dict) or not isinstance(overall, dict):
        return
    cap, spent = budget.get("per_task"), overall.get("budgeted", 0)
    if isinstance(cap, bool) or not isinstance(cap, int) or isinstance(spent, bool) or not isinstance(spent, (int, float)) or spent <= cap:
        return
    from .usage import budget_exception, exception_ceiling
    exc = budget_exception(doc)
    if exc:
        ceiling, basis = exception_ceiling(exc, cap)
        if ceiling is None or spent <= ceiling:
            return
        res.add("USE-003", BLOCK, f"recorded budget {spent:,} {budget.get('metric') or 'weighted'} is past the "
                f"{ceiling:,} that token_budget exception {exc['ref']} covers ({basis}); the next transition waits "
                "for the user", remediation="WAITING_FOR_USER: the person decides again: a new token_budget exception "
                "(with --budget-limit, or in a decide file), split the task, or abort")
        return
    res.add("USE-003", BLOCK, f"recorded budget {spent:,} weighted exceeds {cap:,}; the next transition waits for the user",
            remediation="adlc usage, then an exception for token_budget or a smaller task")


_NO_COMPACT_TARGETS = {"WAITING_FOR_USER", "S_ESCALATE", "FAILURE_TRIAGE"}


def _compact_first(ctx: "Ctx", manifest_path: str, doc: dict, src: str | None, to_state: str, res: Result) -> None:
    """I58: a forward stage change under Claude Code with the main context over context_warn waits for /compact.

    Packets and records are complete at a stage boundary, so compacting there loses little and every later call
    re-reads a fraction of the context. Going back, waiting on the user and triage are never held up.
    """
    if not src or to_state in _NO_COMPACT_TARGETS or src not in ctx.wf["states"] or to_state not in ctx.wf["states"]:
        return
    if ctx.idx(to_state) <= ctx.idx(src):
        return
    from . import usage
    why = usage.compact_required(manifest_path, doc)
    if why:
        res.add("USE-019", BLOCK, f"compact before {to_state}: {why}",
                remediation="stop and ask the person to type /compact (an agent cannot run it), then repeat this "
                            "transition; records and packets carry the task across the compaction")


def _foreign_records(doc: dict, res: Result) -> None:
    """INH-001: name the records copied from another task that this task ignores (B105)."""
    rows = [f"{e.get('gate')} (from {e.get('inherited_from')})" for e in doc.get("exceptions") or []
            if foreign(e) and not e.get("removed_at")]
    rows += [f"approval {a.get('action')} (from {a.get('inherited_from')})" for a in doc.get("approvals") or []
             if foreign(a) and not a.get("consumed_by")]
    if rows:
        res.add("INH-001", WARN, "ignored here, decided for another task: " + ", ".join(rows),
                remediation="a gate this task needs runs here, or the person records a new exception for this task")


def _version_drift(doc: dict, res: Result) -> None:
    from . import version
    started, now = doc.get("adlc_version"), version.current()
    res.inputs["adlc_version"] = now
    if started and now and started != now and doc.get("version_ack") != now:
        res.add("MAN-016", WARN, f"task started on ADLC Framework {started}, running {now}: re-read "
                                 f"{(CORE / 'core' / 'operating-prompt.md').as_posix()} and read "
                                 f"{(CORE / 'CHANGELOG.md').as_posix()} for {started} -> {now} before the next "
                                 "transition; rules may have changed",
                remediation="continue under the new rules, or tell the user if a change affects this task")


def standing_gates(doc: dict) -> set[str]:
    """Gates a standing approval still covers: this task, and not past expires."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    names: set[str] = set()
    for rec in doc.get("approvals") or []:
        if rec.get("action") != "standing":
            continue
        if rec.get("task_id") and rec.get("task_id") != doc.get("task_id"):
            continue
        exp = rec.get("expires") or ""
        try:
            when = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
        if when < now:
            continue
        names.update(rec.get("gates") or [])
    return names


def _gate_spec(name: str) -> dict:
    spec = yaml.safe_load(GATES.read_text(encoding="utf-8"))["gates"]
    return spec.get(name.split(":", 1)[0]) or {}


def _gate_home(name: str) -> str:
    """A runner, command, or agent produces this gate. Empty when this module has no check for it."""
    base = name.split(":", 1)[0]
    from . import gates
    if base in gates.REPO_LESS or base in gates.RECORDS or base in gates.REPO_RUNNERS or base in gates.ON_COMMAND \
            or base in gates.PER_REPO or base == "deterministic_validation":
        return base
    spec = _gate_spec(base)
    if spec.get("agent") or spec.get("commands"):
        return base
    return ""


def _required_gates(ctx: Ctx, res: Result, rule: str = "MAN-012", manifest_path: str = "") -> None:
    excepted = {e.get("gate") for e in ctx.doc.get("exceptions", [])
                if all(e.get(k) for k in APPROVAL_FIELDS) and not e.get("test_ids") and not e.get("removed_at")
                and not foreign(e) and exception_live(e, ctx.doc)}
    excepted |= standing_gates(ctx.doc)
    strict = set(ctx.tpl.get("no_silent_na", []))
    for name in ctx.tpl.get("required_gates", []):
        status = _gate(ctx.doc, name)
        if status == "NOT_APPLICABLE" and name in strict and name not in excepted:
            res.add("MAN-015", BLOCK, f"gate {name} is NOT_APPLICABLE: SDET must run it, or a human records an exception "
                                      "(e.g. deferred to the post-merge run on a named environment)")
            continue
        if status in ("PASS", "NOT_APPLICABLE") or (status == "NOT_APPLICABLE" and name in excepted):
            continue
        if name in excepted and name not in NEVER_WAIVABLE:
            continue
        from .exceptions import repo_standing
        carried = repo_standing(ctx.doc, name)
        if carried:
            res.add("MAN-028", INFO, f"required gate {name} is covered by the repository exception {carried['from_task']} "
                                     f"recorded ({carried['approver']}, follow-up {carried['follow_up']}): this task "
                                     f"changes nothing under {carried['scope']}")
            continue
        home = _gate_home(name)
        detail = f" ({ctx.doc.get('task_type') or DEFAULT_TYPE} template)"
        if not home:
            detail += "; this module has no check for it"
        fix = None
        if name in CARRY_ACROSS_REPAIR and _in_repair(ctx.doc):                # I172
            tid = ctx.doc.get("task_id") or "<task>"
            fix = (f"re-run it, or, when both reviewers found the repair has no runtime effect on what {name} covers, "
                   f"the person carries the earlier record over: adlc approval add --id {tid} --for gate_exception "
                   f"--exception --gate {name} --approver \"<person>\" --reason \"repair after PR_CLOSEOUT: <files>; "
                   f"reviewers: <runtime reach>\" --scope \"{tid} {name} carried across the repair\" "
                   f"--no-follow-up \"the next task's run covers it\"")
            if name in ("system_tests", "full_regression") and manifest_path and smoke_needed(manifest_path, ctx.doc):
                fix += f"; the repair touches security, so carrying or waiving it still needs a role smoke (MAN-024): {SMOKE_FIX}"
        res.add(rule, BLOCK, f"required gate {name} is {status or 'not recorded'}{detail}", remediation=fix)


CARRY_ACROSS_REPAIR = {"system_tests", "component_tests", "branch_environment", "full_regression"}


def _in_repair(doc: dict) -> bool:
    return any(h.get("from") == "PR_CLOSEOUT" and h.get("to") in ("FAILURE_TRIAGE", "IMPLEMENTATION")
               for h in doc.get("state_history") or [])


def _patch(repo: str, base: str, cached: bool) -> str:
    from .gitio import git
    args = ["diff", "--cached", base] if cached else ["diff", base]
    return git(repo, *args)


def _worktree_agrees(doc: dict, res: Result) -> None:
    """The checkout that will be committed and the task worktree must hold the same change against the base."""
    trees = [w for w in ((doc.get("workspace") or {}).get("worktrees") or [])
             if w.get("purpose") == "task" and not w.get("removed_at") and w.get("path")]
    if not trees:
        return
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        path = entry.get("path") or ""
        base = (doc.get("scope") or {}).get("base_commit") or entry.get("baseline_commit") or entry.get("base_commit") or ""
        if not path or not base or not Path(path).is_dir():
            continue
        tree = next((w["path"] for w in trees if w.get("branch") and w.get("branch") == entry.get("branch")), "")
        if not tree and len(trees) == 1:
            tree = trees[0]["path"]
        if not tree or not Path(tree).is_dir() or Path(path).resolve() == Path(tree).resolve():
            continue
        try:
            staged, held = _patch(path, base, True), _patch(tree, base, False)
        except (RuntimeError, OSError) as e:
            res.add("MAN-022", BLOCK, f"{entry.get('name') or path}: cannot compare the commit checkout with the task worktree: {e}")
            continue
        if staged != held:
            res.add("MAN-022", BLOCK, f"{entry.get('name') or path}: the staged change differs from the task worktree {tree}",
                    remediation="commit from the task worktree, or copy its change into the checkout before staging")


def _defects(doc: dict, res: Result) -> None:
    """Bug raising -> bug fixing before the PR: what the change broke is fixed; what it found is raised."""
    for d in doc.get("defects", []):
        did, cls, st = d.get("id", "?"), d.get("class"), d.get("status")
        if cls == "CODE_UNDER_CHANGE" and st not in ("fixed",):
            res.add("MAN-014", BLOCK, f"defect {did} was introduced by this change and is {st}: fix it before the PR")
        elif cls in ("APPLICATION", "SECURITY") and st == "open" and not d.get("bug"):
            res.add("MAN-014", BLOCK, f"defect {did} ({cls}) found by {d.get('found_by', '?')} is open with no bug raised: "
                                      "raise it (defect-analyst, with the run report) or record why it is deferred")


def _independence(doc: dict, res: Result) -> None:
    authors = {a.lower() for a in doc.get("implementation", {}).get("authors", [])}
    reviewers = doc.get("reviews", {}).get("reviewers", {})
    for review, who in reviewers.items():
        if who and who.lower() in authors:
            res.add("MAN-011", BLOCK, f"{review} by {who}, who is an author of the change (no self-review)")
    a, b = reviewers.get("implementation_review"), reviewers.get("fresh_context_review")
    if a and b and a.lower() == b.lower():
        res.add("MAN-011", BLOCK, f"implementation and fresh-context reviews both by {a}: the second needs a new context")


def changed_repos(doc: dict) -> list[dict]:
    """Repos the task changes. Entries without a role: the first is primary, the rest are references."""
    repos = doc.get("scope", {}).get("repositories", [])
    return [r for i, r in enumerate(repos) if r.get("role", "primary" if i == 0 else "reference") in ("primary", "dependency")]


def _check_linked(doc: dict, res: Result) -> None:
    repos = changed_repos(doc)
    by_name = {r["name"]: r for r in repos}
    approvals = [a for a in doc.get("approvals", []) if a.get("action") == "base_branch"]
    for r in repos:
        if r.get("branch") and len(repos) > 1 and not any(
                r["name"] in a.get("scope", "") or (r.get("upstream_repo") or "~") in a.get("scope", "") for a in approvals):
            res.add("MAN-006", BLOCK, f"{r['name']}: no base_branch approval naming this repo (ask before creating its branch)")
        for dep in r.get("depends_on", []):
            if dep not in by_name:
                res.add("MAN-008", BLOCK, f"{r['name']} depends_on unknown repository '{dep}'")
            elif r.get("pull_request") and not by_name[dep].get("pull_request"):
                res.add("MAN-008", BLOCK, f"{r['name']} has a PR but its dependency {dep} has none: open dependency PRs first")
        if r.get("role") == "dependency" and r.get("branch") and not r.get("version_link"):
            res.add("MAN-009", BLOCK, f"{r['name']}: dependency change without version_link (how does the primary consume it?)")


def per_repo_gate_guards(doc: dict) -> list[dict]:
    """With more than one changed repo, branch_scope and dco must pass for each one (MAN-007)."""
    repos = changed_repos(doc)
    if len(repos) < 2:
        return []
    return [{"gate": f"{g}:{r['name']}", "eq": "PASS"} for r in repos for g in ("branch_scope", "dco")]


def _guards_for(ctx: Ctx, src: str, to_state: str) -> list[dict]:
    guards = ctx.entry_guards(to_state) + ctx.wf.get("transition_guards", {}).get(f"{src}->{to_state}", [])
    if ctx.idx(to_state) > ctx.idx(src):
        guards += ctx.wf.get("exit_guards", {}).get(src, {}).get("forward", [])
    return guards


REPAIR_MOVES = {("QUALITY_GATE", "IMPLEMENTATION"), ("SYSTEM_TEST_EXECUTION", "FAILURE_TRIAGE")}


def _regression_fix_needed(doc: dict, src: str | None, to_state: str) -> bool:
    return (src, to_state) in REPAIR_MOVES and _gate(doc, "full_regression") == "FAIL"


def _guard_object(doc: dict, guard: dict) -> str:
    """The object a guarded approval covers. A guard with no object covers the task."""
    named = guard.get("object")
    if named:
        return str(named)
    return str(doc.get("task_id") or "")


def _approval_live(doc: dict, rec: dict, action: str, obj: str | None = None) -> bool:
    if rec.get("action") != action or rec.get("consumed_by") or not all(rec.get(k) for k in APPROVAL_FIELDS):
        return False
    if foreign(rec):
        return False
    if rec.get("for_later"):
        covered = obj if obj is not None else _guard_object(doc, {"approval": action})
        return bool(rec.get("session")) and rec.get("session") == doc.get("session_id") and rec.get("scope") == covered
    return True


def _open_approval(doc: dict, action: str) -> dict | None:
    obj = _guard_object(doc, {"approval": action})
    return next((a for a in doc.get("approvals", []) if _approval_live(doc, a, action, obj)), None)


def _own_gates_on_exit(ctx: Ctx, src: str, to_state: str, guards: list[dict], res: Result) -> None:
    """TRN-004: a gate owned by `src` that a later state's entry guard needs is checked when `src` ends."""
    if src not in ctx.path or to_state not in ctx.path or ctx.path.index(to_state) != ctx.path.index(src) + 1:
        return
    seen = [g for g in guards if "gate" in g]
    for later in ctx.path[ctx.path.index(to_state) + 1:]:
        for g in ctx.entry_guards(later):
            if "gate" not in g or ctx.gate_state.get(g["gate"]) != src or g in seen:
                continue
            seen.append(g)
            ok, why = ctx.holds(g)
            if not ok:
                res.add("TRN-004", BLOCK, f"leaving {src}: {why} ({later} needs it; {src} owns the gate){_producer(g)}")


def manifest_digest(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stamp_manifest(path: str) -> None:
    p = Path(path)
    try:
        p.with_name(p.name + ".sha256").write_text(manifest_digest(p) + "\n", encoding="utf-8")
    except OSError:
        return


def manifest_tampered(path: str) -> str:
    p = Path(path)
    side = p.with_name(p.name + ".sha256")
    if not p.is_file() or not side.is_file():
        return ""
    try:
        got = side.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if got != manifest_digest(p):
        return "task manifest checksum does not match (edited outside adlc)"
    return ""


# I188: REVIEW-ROUND-3 proposed a commit message ending in `Co-Authored-By: Claude ...` and asked the person whether to
# keep it; CONFIG-FILES-SPLIT committed one. The harness's attribution guidance reaches the session at commit time and
# GRD-010 only refuses afterwards, so the rule is said where the commit is prepared.
COMMIT_LINE = ("commit with `git commit -s` (the person's Signed-off-by) and no Co-authored-by trailer, even when the "
               "harness's attribution guidance asks for one: GRD-010 refuses it and DCO-003 fails the PR")


def transition(manifest_path: str, to_state: str) -> Result:
    res = check(manifest_path)
    res.validator = "manifest-transition"
    res.summary = ""                     # recounted at the end with the transition's own findings
    tampered = manifest_tampered(manifest_path)
    if tampered:
        res.add("MAN-023", BLOCK, tampered, remediation="edit the task through adlc commands so the checksum is rewritten")
    if res.status == "NOT_RUN" or res.inputs.get("schema_invalid"):
        return res                       # the guards below assume the schema's types
    from .records import manifest_lock, persist_requests, settle_requests
    with manifest_lock(manifest_path):
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        if settle_requests(doc):
            if tampered:
                return res.finish()
            saved = persist_requests(manifest_path, doc, "approval request refused")
            if saved.status != "PASS":
                res.findings.extend(saved.findings)
                return res.finish()
            doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    ctx = Ctx(doc)
    src = doc.get("current_state")
    res.inputs.update({"from": src, "to": to_state})
    from . import brief
    brief.on_transition(manifest_path, doc, to_state, res)

    if to_state in ctx.wf["special_states"]:
        if to_state == "WAITING_FOR_USER" and not doc.get("resume_state"):
            res.add("TRN-002", BLOCK, "WAITING_FOR_USER needs manifest.resume_state")
        return res.finish()
    _over_budget(manifest_path, doc, res)
    if src in ("WAITING_FOR_USER", "S_ESCALATE"):
        if to_state != doc.get("resume_state"):
            res.add("TRN-001", BLOCK, f"{src} may only resume to {doc.get('resume_state')}")
        if src == "S_ESCALATE":
            ok, why = ctx.holds(ctx.wf.get("escalation_exit_guard", {"approval": "escalation_decision"}))
            if not ok:
                res.add("TRN-002", BLOCK, f"leaving S_ESCALATE needs a human decision: {why}")
        guards = ctx.entry_guards(to_state)
    else:
        allowed = ctx.next_states(src)
        if to_state not in allowed:
            res.add("TRN-001", BLOCK, f"{src} -> {to_state} is not an allowed transition for "
                                      f"{doc.get('task_type') or DEFAULT_TYPE}",
                    remediation=f"allowed: {', '.join(allowed) or 'none'}")
        guards = _guards_for(ctx, src, to_state)

    for guard in ctx.wf.get("forced_escalation", {}).get(src, []):
        ok, _ = ctx.holds(guard)
        if ok:
            res.add("TRN-003", BLOCK, f"forced escalation in {src}: {guard} - only S_ESCALATE is allowed",
                    remediation="produce templates/escalation-report.md and move to S_ESCALATE")
    _own_gates_on_exit(ctx, src, to_state, guards, res)
    if src == "SYSTEM_TEST_EXECUTION" and to_state == "FAILURE_TRIAGE" and _gate(doc, "full_regression") == "PASS":
        res.add("TRN-005", BLOCK, "full_regression is PASS (no PASS->FAIL): there is nothing to triage",
                remediation="move to QUALITY_GATE; record a real failure (full_regression FAIL) before triage")
    if _regression_fix_needed(doc, src, to_state) and not _open_approval(doc, "regression_fix"):
        res.add("TRN-006", BLOCK, "full_regression found new breaks: ask the user once whether to fix them or raise a bug "
                "and defer", remediation="adlc regression-decision --manifest <m> --fix --approver <who> --reason <why>,"
                " or --defer --bug <KEY> --record <evidence/full-regression.json> ...")
    from . import learn
    learn.on_transition(manifest_path, doc, to_state, res)
    _tracker_guard(ctx, src, to_state, res)
    _compact_first(ctx, manifest_path, doc, src, to_state, res)
    _subtask_guard(ctx, src, to_state, res)
    _before_final_report(ctx, manifest_path, to_state, res)
    _threat_review(ctx, manifest_path, to_state, res)
    if src == "PR_CLOSEOUT" and ctx.idx(to_state) > ctx.idx(src):          # the PR as opened carries the key
        problem = pr_title_problem(doc, (doc.get("pr") or {}).get("title"))
        if problem:
            res.add("MAN-017", BLOCK, f"leaving PR_CLOSEOUT: {problem} (record pr.title as on GitHub)")
    extra = per_repo_gate_guards(doc) if to_state == "PR_CLOSEOUT" and src == "COMMIT_PR" else []
    for guard in guards + extra:
        ok, why = ctx.holds(guard)
        if not ok:
            fix = ("record the failure's class: adlc triage --class <AUTOMATION|CODE_UNDER_CHANGE|TEST_DATA|"
                   "ENVIRONMENT|...> --hypothesis \"...\" --evidence evidence/<record>.json"
                   if "repair.classification" in why and src == "FAILURE_TRIAGE" else
                   "read the PR's CI from GitHub: adlc pr record --pr <PR url>"          # B217
                   if "pr.ci_status" in why or "pr.unresolved_threads" in why else None)
            res.add("MAN-007" if guard in extra else "TRN-002", BLOCK, f"guard not met for {to_state}: {why}",
                    remediation=fix)
    if src == "FRESH_CONTEXT_REVIEW" and to_state == "SYSTEM_TEST_EXECUTION":
        _review_moved(doc, res)
    if src == "DESIGN" and ctx.idx(to_state) > ctx.idx(src):               # clashes are design decisions (I63)
        _consolidation(doc, res)
    if src == "INPUT_VALIDATION" and ctx.idx(to_state) > ctx.idx(src):
        _behaviour_acs(manifest_path, doc, res)
    if to_state == "IMPLEMENTATION_REVIEW" and ctx.idx(src) < ctx.idx(to_state):
        _consolidation_evidence(manifest_path, doc, res)
    if to_state == "COMMIT_PR":
        _required_gates(ctx, res, manifest_path=manifest_path)
        from . import freshness
        freshness.enforce(doc, res)
        _worktree_agrees(doc, res)
        _defects(doc, res)
        _release_snapshots(doc, res)
        _refactor_smoke(manifest_path, doc, res)
        _review_moved(doc, res)
        _security_reopen(doc, res)
        _fix_proof(manifest_path, doc, res)
        _approval_targets(doc, res)
        _http_contract(manifest_path, doc, res)
        _consolidation(doc, res)
        _consolidation_evidence(manifest_path, doc, res)
        _local_run(manifest_path, doc, res)
        _helm_rendered(manifest_path, doc, res)
        _practice(doc, res, manifest_path)
        _deferred_here(manifest_path, doc, res)
    if src == "COMMIT_PR" and to_state == "PR_CLOSEOUT":
        from . import freshness
        freshness.enforce_push(doc, res)
    if to_state == "IMPLEMENTATION":
        _as_built(manifest_path, doc, res)
    if src == "INTAKE":
        from .capabilities import coverage_gap
        gap = coverage_gap(manifest_path, doc)
        if gap:
            res.add("COV-010", BLOCK, gap, remediation="record the coverage numbers on the base before design")
    from . import packets
    packets.enforce(manifest_path, to_state, doc, res)
    return res.finish()


def _as_built(manifest_path: str, doc: dict, res: Result) -> None:
    """A brownfield task may not enter implementation after HEAD moves without a new as-built record."""
    recorded = str((doc.get("scope") or {}).get("as_built_commit") or "")
    if not recorded:
        return
    repos = (doc.get("scope") or {}).get("repositories") or []
    repo = next((r.get("path") for r in repos if isinstance(r, dict) and r.get("path")), "")
    if not repo or not Path(repo).is_dir():
        res.add("ASB-002", BLOCK, "the checkout named by as_built_commit is missing",
                remediation="restore the repository checkout, then run adlc as-built record --manifest <task>")
        return
    from .gitio import head
    try:
        current = head(repo)
    except (RuntimeError, OSError) as exc:
        res.add("ASB-002", BLOCK, f"cannot read HEAD of the as-built checkout: {exc}",
                remediation="restore the repository checkout, then run adlc as-built record --manifest <task>")
        return
    if not current or current == recorded:
        return
    cover = ""
    try:
        cover = str(json.loads((Path(manifest_path).parent / "evidence" / "as-built.json").read_text(encoding="utf-8")).get("commit") or "")
    except (OSError, ValueError):
        cover = ""
    if cover != current:
        res.add("ASB-001", BLOCK, f"HEAD {current[:12]} moved past the as-built commit {recorded[:12]}",
                remediation="review the move, then run adlc as-built record --manifest <task>")


def gaps(manifest_path: str) -> list[str]:
    """Every missing gate, packet, evidence, or person approval that blocks the default next move."""
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["manifest could not be read"]
    ctx = Ctx(doc)
    src = doc.get("current_state") or ""
    waiting = src in ("WAITING_FOR_USER", "S_ESCALATE")
    default = (doc.get("resume_state") or "") if waiting else (ctx.default_next(src) or "")
    if not default:
        return ["resume_state absent"] if waiting else []
    missing: list[str] = []
    if waiting:
        guards = list(ctx.entry_guards(default))
    else:
        guards = _guards_for(ctx, src, default)
    for guard in guards:
        ok, why = ctx.holds(guard)
        if not ok:
            kind = "person approval" if "approval" in guard else "gate"
            missing.append(f"{kind} absent: {why}")
    from . import packets
    need = packets.PACKET_FOR.get(default)
    if need and not packets.packet_path(manifest_path, need).is_file():
        missing.append(f"packet absent: packets/{need}.md (do not invent it)")
    try:
        report = transition(manifest_path, default)
    except (OSError, ValueError, RuntimeError):
        return missing
    for finding in report.findings:
        if finding.severity != BLOCK or finding.approved_by:
            continue
        escalation = finding.rule_id == "TRN-002" and "leaving S_ESCALATE" in finding.message
        if finding.rule_id == "TRN-002" and not escalation:
            continue
        missing.append(f"{finding.rule_id}: {finding.message}")
    return missing


def _release_snapshots(doc: dict, res: Result) -> None:
    """SNAPSHOT coordinates on a release-bound branch are not a reproducible build."""
    import subprocess
    bound = re.compile(r"(?i)(^|/)(releases?(?:[/_-][^/]*)?|master|main)(/|$)")
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        path = entry.get("path") or ""
        base = str(entry.get("base_branch") or "")
        if not path or not Path(path).is_dir():
            continue
        try:
            branch = subprocess.run(["git", "-C", path, "rev-parse", "--abbrev-ref", "HEAD"],
                                    capture_output=True, text=True, encoding="utf-8", timeout=15).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            branch = ""
        if not (bound.search(branch) or bound.search(base)):
            continue
        hits = []
        for pom in Path(path).rglob("pom.xml"):
            if "target" in pom.parts:
                continue
            try:
                text = pom.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "-SNAPSHOT" in text:
                seen = datetime.fromtimestamp(pom.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                hits.append(f"{pom.relative_to(path).as_posix()}@{seen}")
        if hits:
            res.add("DEPSEC-003", BLOCK, f"SNAPSHOT on release-bound {branch or base}: {', '.join(hits[:5])}",
                    remediation="pin a release version, or record the resolved snapshot timestamp on the dependency-security run")


CODE_REVIEWS = ("implementation_review", "fresh_context_review")


def _review_moved(doc: dict, res: Result, names: tuple[str, ...] = CODE_REVIEWS) -> None:
    """B131: both code reviews must be of the tree that goes on. MOSIP-45835 re-ran implementation_review after two
    repairs but walked through FRESH_CONTEXT_REVIEW in one second on the fresh-context verdict of the code before them."""
    reviews = doc.get("reviews") or {}
    repos = (doc.get("scope") or {}).get("repositories") or []
    path = repos[0].get("path") if repos else ""
    if not path:
        return
    now = digest = None
    for name in names:
        recorded = (reviews.get("reviewed_at_commit") or {}).get(name)
        recorded_digest = (reviews.get("reviewed_at_digest") or {}).get(name)
        if not (recorded or recorded_digest):
            continue
        try:
            from .gitio import head, worktree_digest
            if recorded and now is None:
                now = head(path)
            if recorded_digest and digest is None:
                digest = worktree_digest(path)
        except (RuntimeError, OSError):
            return
        if (recorded and now and now != recorded) or (recorded_digest and digest and digest != recorded_digest):
            fix = ("adlc fresh-review, then a new-context reviewer records it: adlc review record --review "
                   "fresh_context_review" if name == "fresh_context_review"
                   else "adlc review record --review implementation_review")
            res.add("MAN-025", BLOCK, f"the checkout moved after {name}; the review is of other code: record it again",
                    remediation=fix)


def _security_reopen(doc: dict, res: Result) -> None:
    """Unresolved security findings reopen the review. A PASS clears them once every such row is fixed or accepted."""
    findings = (doc.get("reviews") or {}).get("findings") or {}
    open_security = False
    for rows in findings.values() if isinstance(findings, dict) else []:
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            tagged = str(row.get("severity") or "").lower() == "security" or str(row.get("category") or "").lower() == "security"
            if tagged and str(row.get("status") or "open").lower() not in ("fixed", "accepted"):
                open_security = True
    sec = str((doc.get("reviews") or {}).get("security_review") or "NOT_STARTED")
    if open_security and sec in ("NOT_STARTED", "NOT_APPLICABLE", "PASS"):
        res.add("MAN-027", BLOCK, "an unresolved security finding reopens security_review",
                remediation="mark the finding fixed or accepted, then record security_review PASS")


def _approval_targets(doc: dict, res: Result) -> None:
    covered: set[str] = set()
    limited = False
    for rec in (doc.get("approvals") or []) + (doc.get("exceptions") or []):
        if rec.get("targets"):
            limited = True
            covered.update(rec["targets"])
    if not limited:
        return
    extra = []
    for rows in ((doc.get("reviews") or {}).get("findings") or {}).values():
        if isinstance(rows, list):
            extra.extend(str(row.get("id")) for row in rows if isinstance(row, dict) and row.get("id") and str(row.get("id")) not in covered)
    if extra:
        res.add("APR-002", BLOCK, "a finding appeared after the approval: " + ", ".join(extra),
                remediation="ask the user again; a new finding needs a new approval")


SCANNED_SUFFIXES = {".java", ".kt", ".yaml", ".yml", ".properties", ".xml"}


def deferred_to(manifest_path: str, task_id: str) -> list[tuple[str, str]]:
    """(other task, gate) pairs that other tasks under the same tasks root deferred to `task_id`."""
    out = []
    here = Path(manifest_path).resolve()
    for other in sorted(here.parent.parent.glob("*/task-manifest.json")):
        if other.resolve() == here:
            continue
        try:
            odoc = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for e in odoc.get("exceptions") or []:
            if e.get("deferred_to") == task_id and not e.get("removed_at") and e.get("gate") and exception_live(e, odoc):
                out.append((str(odoc.get("task_id") or other.parent.name), e["gate"]))
    return out


def _deferred_here(manifest_path: str, doc: dict, res: Result) -> None:
    """DEF-001: a gate another task deferred to this one must PASS here. Excepting it again would drop the check."""
    for owner, gate in deferred_to(manifest_path, str(doc.get("task_id") or "")):
        status = _gate(doc, gate)
        again = any(e.get("gate") == gate and not e.get("removed_at") and not foreign(e) and exception_live(e, doc)
                    for e in doc.get("exceptions") or [])
        if status != "PASS" or again:
            res.add("DEF-001", BLOCK, f"{owner} deferred {gate} to this task: it must PASS here"
                    + (" (it is excepted again here)" if again else f" (it is {status or 'not recorded'})"),
                    remediation=f"run {gate} in this task; it closes {owner}'s deferral too")


def _repo_base(doc: dict, entry: dict) -> str:
    """The commit the task started from for this repository: its baseline_commit, else the task base.

    B140: the task base is `scope.base_commit` (what `adlc task`, gates and branch read). Reading only a top-level
    `base` found none on MOSIP-45835, so COMMIT_PR blocked on every finding that was already on the base (ROLE-001
    listed ~120 keys, AUTH-002 and TST-001 on untouched files) instead of only the ones the task introduced."""
    scope = doc.get("scope") or {}
    return str(entry.get("baseline_commit") or entry.get("base_commit") or scope.get("base_commit")
               or doc.get("base") or "").strip()


def _base_tree(repo: str, base: str) -> Path | None:
    """The scanned file types of `repo` at `base`, extracted once into a temp cache. None when git cannot give it.

    The working tree is never touched: the files come from `git archive`, keyed by the resolved commit.
    """
    import hashlib
    import io
    import tarfile
    import tempfile
    from .gitio import git
    try:
        sha = git(repo, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    except (RuntimeError, OSError):
        return None
    key = hashlib.sha256(f"{Path(repo).resolve()}|{sha}".encode("utf-8")).hexdigest()[:16]
    dest = Path(tempfile.gettempdir()) / "adlc-base" / key
    done = dest / ".complete"
    if done.is_file():
        return dest
    import subprocess
    try:
        out = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha], capture_output=True, check=True)
    except (subprocess.CalledProcessError, OSError):
        return None
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        for member in tar.getmembers():
            name = member.name
            if not member.isfile() or Path(name).suffix.lower() not in SCANNED_SUFFIXES:
                continue
            if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            if src is not None:
                target.write_bytes(src.read())
    done.write_text(sha, encoding="utf-8")
    return dest


def _repo_renames(repo: str, base: str) -> dict[str, str]:
    """B187: moved path -> path at base, both as the practice scans name them (relative to `repo` for the branch, to
    the archive root, the git top, for the base). {} when git cannot say."""
    from .gitio import rename_sources, top
    try:
        root = top(repo)
        prefix = Path(repo).resolve().relative_to(root.resolve()).as_posix()
        pairs = rename_sources(repo, base)
    except (RuntimeError, OSError, ValueError):
        return {}
    lead = "" if prefix in ("", ".") else prefix + "/"
    return {new[len(lead):]: old for new, old in pairs.items() if new.startswith(lead)}


def _keys(message: str) -> set[str]:
    return {k.strip() for k in message.split(":", 1)[-1].split(",") if k.strip()}


def _renamed(message: str, renames: dict[str, str]) -> str:
    """B187: the message as the base scan wrote it, when it names a file this task moved (`<path>: ...`)."""
    name, sep, rest = message.partition(": ")
    return f"{renames[name]}{sep}{rest}" if sep and name in renames else message


def _only_new(findings: list, base_findings: list, base: str, renames: dict[str, str] | None = None) -> list:
    """BLOCK findings this task introduced; ones already present at `base` become WARN (history, a follow-up).

    A finding is pre-existing when the base scan reports the same rule and message. ROLE-001 lists keys, so only the
    keys missing on the branch but present on the base are compared, and the finding keeps just the new keys.

    B187: `renames` (moved path -> its path at base, `gitio.rename_sources`) lets a finding in a moved file match the
    base finding under the file's old name, as robustness and coding-standards already do. Without it, a service
    merge that moves a whole module blocked COMMIT_PR on every finding the module already had.
    """
    renames = renames or {}
    seen = {(f.rule_id, f.message) for f in base_findings if f.severity == BLOCK}
    base_roles = set().union(*[_keys(f.message) for f in base_findings if f.rule_id == "ROLE-001"] or [set()])
    out = []
    for f in findings:
        if f.severity != BLOCK:
            continue
        if f.rule_id == "ROLE-001":
            new = sorted(_keys(f.message) - base_roles)
            if new:
                f.message = "authorizedRoles keys with no test-config value (new in this task): " + ", ".join(new)
            else:
                f.severity = WARN
                f.message += f" (already on base {base[:12]}: not introduced by this task)"
        elif (f.rule_id, f.message) in seen:
            f.severity = WARN
            f.message += f" (already on base {base[:12]}: not introduced by this task)"
        elif (f.rule_id, _renamed(f.message, renames)) in seen:
            f.severity = WARN
            old = _renamed(f.message, renames).partition(": ")[0]
            f.message += f" (already on base {base[:12]} as {old}, moved by this task: not introduced by it)"
        out.append(f)
    return out


def _rule_approved(manifest_path: str, findings: list) -> list:
    """A COMMIT_PR scan finding a person accepted (B101): a row in the task's approvals.yaml (`adlc approval add
    --rule <id> --target <path or glob>`), the same route the robustness and expected-diff gates read. The finding stays
    in the report as APPROVED by that person; a row for another rule or path covers nothing."""
    if not manifest_path:
        return findings
    approvals = Path(manifest_path).parent / "approvals.yaml"
    if not approvals.is_file():
        return findings
    import fnmatch
    from .expected_diff import load_approvals
    try:
        rows = load_approvals(str(approvals))
    except (OSError, ValueError):
        return findings
    for row in rows:
        if str(row.get("status", "")).upper().startswith(("SUPERSEDED", "REVOKED")):
            continue
        rule, target = str(row.get("rule_id") or ""), str(row.get("target") or "").replace("\\", "/")
        if not rule or not target or not row.get("approver") or not row.get("reason"):
            continue
        for f in findings:
            if f.rule_id != rule or f.severity != BLOCK or f.approved_by:
                continue
            where = (f.path or f.message.split(":", 1)[0]).replace("\\", "/")
            if where == target or fnmatch.fnmatchcase(where, target):
                f.approved_by = str(row["approver"])
    return findings


def _practice(doc: dict, res: Result, manifest_path: str = "") -> None:
    from .practice import run
    decisions = [str(row.get("key")) for row in doc.get("decisions") or [] if isinstance(row, dict)]
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        path = entry.get("path") or ""
        if not path or not Path(path).is_dir():
            continue
        probe = run(path, decisions)
        base = _repo_base(doc, entry)
        tree = _base_tree(path, base) if base else None
        found = (_only_new(probe.findings, run(str(tree), decisions).findings, base, _repo_renames(path, base))
                 if tree is not None else [f for f in probe.findings if f.severity == BLOCK])
        res.findings.extend(_rule_approved(manifest_path, found))


def _consolidation(doc: dict, res: Result) -> None:
    from .capabilities import missing_decisions
    missing = missing_decisions(doc)
    if missing:
        res.add("CON-001", BLOCK, "service-consolidation needs a decision for: " + ", ".join(missing),
                remediation="adlc decision add --key <item> --value <what was decided>")


def _behaviour_acs(manifest_path: str, doc: dict, res: Result) -> None:
    """B152: REQ-007 ran only as the requirement_clarity gate, whose IMPACT_ANALYSIS guard is skipped when
    ACCEPTANCE_REVIEW is off the path (refactor, service-consolidation), so their behaviour ACs were never required."""
    from .systest import BEHAVIOUR_PRESERVING
    if doc.get("task_type") not in BEHAVIOUR_PRESERVING:
        return
    from . import requirement_clarity
    for f in requirement_clarity.run(manifest_path).findings:
        if f.severity == BLOCK:
            res.add(f.rule_id, BLOCK, f"leaving INPUT_VALIDATION: {f.message}",
                    remediation="adlc ac add --ac AC-N --text \"WHEN ... THE SYSTEM SHALL ...\" [--api] for each "
                                "behaviour to keep (endpoints, error bodies, auth outcomes, base tests green)")


def _consolidation_evidence(manifest_path: str, doc: dict, res: Result) -> None:
    """CON-002: the clash analyses ran on the merged tree, and their findings each have a decision (I63)."""
    if doc.get("task_type") != "service-consolidation":
        return
    from .capabilities import consolidation_evidence
    for problem, command in consolidation_evidence(Path(manifest_path).parent / "evidence"):
        res.add("CON-002", BLOCK, f"service-consolidation: {problem}", remediation=command)


def _local_run(manifest_path: str, doc: dict, res: Result) -> None:
    """LRN-001/002: a person's local_run decision asks for a local run without the environment (I64)."""
    from .capabilities import local_run_gaps, local_run_wanted
    if not local_run_wanted(doc):                  # the person can reopen the decision as "not needed"
        return
    repos = [e.get("path") for e in (doc.get("scope") or {}).get("repositories") or []
             if e.get("path") and Path(e["path"]).is_dir()]
    for rule, problem, fix in local_run_gaps(Path(manifest_path).parent / "evidence", repos):
        res.add(rule, BLOCK, f"local_run decision: {problem}", remediation=fix)


def _helm_rendered(manifest_path: str, doc: dict, res: Result) -> None:
    from .capabilities import helm_gap
    evidence = str(Path(manifest_path).parent / "evidence")
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        path = entry.get("path") or ""
        if path and Path(path).is_dir():
            gap = helm_gap(path, evidence)
            if gap:
                res.add("HELM-001", BLOCK, gap)


def _http_contract(manifest_path: str, doc: dict, res: Result) -> None:
    from . import http_contract
    evidence = str(Path(manifest_path).parent / "evidence")
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        path = entry.get("path") or ""
        if not path or not Path(path).is_dir():
            continue
        probe = http_contract.run(path, evidence=evidence)
        base = _repo_base(doc, entry)
        tree = _base_tree(path, base) if base else None
        if tree is not None:
            # ROLE-002 compares recorded runs (already a base-vs-branch check), so it is never downgraded here
            base_findings = [f for f in http_contract.run(str(tree), evidence=evidence).findings if f.rule_id != "ROLE-002"]
            found = _only_new(probe.findings, base_findings, base)
        else:
            found = [f for f in probe.findings if f.severity == BLOCK]
        res.findings.extend(_rule_approved(manifest_path, found))


FIX_PROOF_REVIEWS = ("implementation_review", "fresh_context_review", "security_review")


def _fix_proof(manifest_path: str, doc: dict, res: Result) -> None:
    findings = (doc.get("reviews") or {}).get("findings") or {}
    rows = []
    if isinstance(findings, dict):
        for review, value in findings.items():
            # B141: red-then-green proves a code fix. design_readiness / plan_readiness / testcase_readiness findings
            # are fixed in packets (MOSIP-45835: DR-1..DR-12, PR-1..PR-10 asked for a pre-fix failing run of a document).
            if review not in FIX_PROOF_REVIEWS:
                continue
            if isinstance(value, list):
                rows.extend(row for row in value if isinstance(row, dict))
    # A finding accepted as a known limitation was not fixed, so there is nothing to prove red-then-green (B101).
    fixed = [str(row.get("id")) for row in rows if str(row.get("status") or "open").lower() != "accepted"]
    if not fixed:
        return
    proof = Path(manifest_path).parent / "evidence" / "fix-proof.json"
    try:
        data = json.loads(proof.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if data is None:
        found = [Finding("FIX-001", BLOCK, f"a fixed review finding ({', '.join(fixed)}) needs evidence/fix-proof.json: "
                         "red on the pre-fix tree, green after", path="evidence/fix-proof.json",
                         remediation="record before_exit_code (non-zero) and after_exit_code 0; when no pre-fix run is "
                                     "possible, the person approves it: approval add --rule FIX-001 --target "
                                     "evidence/fix-proof.json --reason <what verified the fix>")]
    else:
        before, after = data.get("before_exit_code"), data.get("after_exit_code")
        found = [] if before not in (0, "0", None) and after in (0, "0") else [
            Finding("FIX-001", BLOCK, "fix-proof.json must show a failing before_exit_code and after_exit_code 0",
                    path="evidence/fix-proof.json")]
    res.findings.extend(_rule_approved(manifest_path, found))


def _refactor_smoke(manifest_path: str, doc: dict, res: Result) -> None:
    """A refactor that waives the suite and touches security or exception handling still needs a role-negative smoke."""
    from .systest import BEHAVIOUR_PRESERVING
    if doc.get("task_type") not in BEHAVIOUR_PRESERVING or not _waived_suite_gates(doc):
        return
    if not touches_security(doc):
        return
    if not smoke_proved(manifest_path):
        res.add("MAN-024", BLOCK, "refactor touches security or exception handling and waives system_tests or full_regression: "
                "record a real-stack smoke that asserts 401/403", remediation=SMOKE_FIX)


SMOKE_FIX = ("adlc run --kind smoke --expect 401 --expect 403 --out <task>/evidence/smoke.json -- "
             "<script that calls the stack and exits non-zero when a status differs>")


def smoke_needed(manifest_path: str, doc: dict) -> bool:
    """I173: whether waiving or carrying the suite would still leave MAN-024 asking for a role smoke, so the person
    is told with the waiver line, not after it."""
    from .systest import BEHAVIOUR_PRESERVING
    return (doc.get("task_type") in BEHAVIOUR_PRESERVING and touches_security(doc)
            and not smoke_proved(manifest_path))


def touches_security(doc: dict) -> bool:
    touched = False
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        path = entry.get("path") or ""
        base = (doc.get("scope") or {}).get("base_commit") or entry.get("baseline_commit") or entry.get("base_commit") or ""
        if not path or not base or not Path(path).is_dir():
            continue
        try:
            from .gitio import changed_or_wide
            mode, names, _why = changed_or_wide(path, base)
        except (RuntimeError, OSError):
            mode, names = "wide", {}
        if mode == "wide":
            touched = True
            continue
        if any(re.search(r"(?i)(security|exception|auth)", p) for p in names):
            touched = True
    return touched


def smoke_proved(manifest_path: str) -> bool:
    folder = Path(manifest_path).parent / "evidence"
    if not folder.is_dir():
        return False
    return any(_smoke_proves(p) for p in list(folder.glob("smoke*.json")) + list(folder.glob("system-tests*.json")))


def _smoke_proves(path: Path) -> bool:
    """B219: a passing `adlc run` record holds the command and exit code, not the output. It proves 401/403 when it
    names them (--expect, or on its command line) and passed; a system-tests record still counts by its text."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    try:
        rec = json.loads(text)
    except ValueError:
        rec = None
    if isinstance(rec, dict) and "exit_code" in rec:
        if rec.get("exit_code") != 0 or rec.get("role") == "baseline":
            return False
        named = set(map(str, rec.get("expects") or [])) | set(re.findall(r"\b40[13]\b", str(rec.get("command") or "")))
        if named & {"401", "403"}:
            return True
        return path.name.startswith("system-tests") and ("401" in text or "403" in text)
    return "401" in text or "403" in text


LOOP_WARN_ROUND, LOOP_STOP_ROUND = 2, 3


def loop_rounds(doc: dict, src: str, to_state: str) -> int:
    """Which return to `to_state` this move is: 0 when it is not a move back. Moves out of FAILURE_TRIAGE are left out:
    that repair loop has its own bound (repair.attempt_count)."""
    ctx = Ctx(doc)

    def back(a: str, b: str) -> bool:
        return a != "FAILURE_TRIAGE" and 0 <= ctx.idx(b) < ctx.idx(a)
    if not src or not back(src, to_state):
        return 0
    before = sum(1 for h in doc.get("state_history") or [] if h.get("to") == to_state and back(h.get("from") or "", to_state))
    return before + 1


def _loop_check(doc: dict, src: str, to_state: str, res: Result) -> None:
    """The loop detector (I55/I56). The second return to a state says so and states the stop rule; from the third, a
    person decides that another round is worth it (decision loop.<STATE>.<round>), so an agent cannot keep going alone."""
    n = loop_rounds(doc, src, to_state)
    if n < LOOP_WARN_ROUND:
        return
    rule = ("fix MAJOR findings; a MINOR finding found after the first full review becomes a known limitation the person "
            "accepts (limitation add --by), and the review records PASS_WITH_LIMITATIONS")
    if n < LOOP_STOP_ROUND:
        res.add("LOOP-001", WARN, f"return {n} to {to_state} (from {src}). Stop rule: {rule}")
        return
    key = f"loop.{to_state}.{n}"
    if any(d.get("key") == key and d.get("by") for d in doc.get("decisions") or []):
        res.add("LOOP-001", WARN, f"return {n} to {to_state}: the person decided another round ({key})")
        return
    res.add("LOOP-002", BLOCK, f"return {n} to {to_state} (from {src}): the task is looping; a person decides whether "
                               f"another round is worth it. Stop rule: {rule}",
            remediation=f"the person runs: adlc decision add --id <task> --key {key} --value <why another round> "
                        f"--by <person> --source <where they said it>; or record the findings as limitations instead")


def apply(manifest_path: str, to_state: str, note: str = "") -> Result:
    """Check the transition and, only if it passes, record it. The single way state moves."""
    from .records import manifest_lock
    with manifest_lock(manifest_path):
        res = _apply_locked(manifest_path, to_state, note)
    if to_state == "COMMIT_PR" and res.status == "PASS":
        res.add("NXT-006", INFO, COMMIT_LINE)          # I188
    return res


def _apply_locked(manifest_path: str, to_state: str, note: str = "") -> Result:
    try:
        pre = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pre = {}
    src = pre.get("current_state")
    if src:
        ctx = Ctx(pre)
        default = ctx.default_next(src)
        if default and to_state != default and to_state in ctx.next_states(src) and not note.strip():
            res = Result("manifest-transition", inputs={"from": src, "to": to_state})
            res.add("TRN-007", BLOCK, f"{src} -> {to_state} is not the default next ({default}); pass --note with why",
                    remediation="adlc manifest <m> --to <state> --apply --note <reason>")
            return res.finish()
    res = transition(manifest_path, to_state)
    if src and res.status == "PASS":
        before = len(res.findings)
        _loop_check(pre, src, to_state, res)
        if len(res.findings) > before:
            res.summary = ""                 # recount with the loop finding
            res.finish()
    if res.status != "PASS":
        return res
    p = Path(manifest_path)
    doc = json.loads(p.read_text(encoding="utf-8"))
    ctx = Ctx(doc)
    src = doc.get("current_state")
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc.setdefault("state_history", []).append({"from": src, "to": to_state, "note": note, "at": at})
    doc.setdefault("usage_marks", []).append({"label": f"{src}->{to_state}", "at": at, "state": to_state})
    if src == "WAITING_FOR_USER":                     # resuming: resume_state is consumed
        doc.pop("resume_state", None)
    if to_state in ctx.wf["special_states"]:
        guards = []
    elif src in ("WAITING_FOR_USER", "S_ESCALATE"):
        guards = ctx.entry_guards(to_state)
        if src == "S_ESCALATE":
            guards.append(ctx.wf.get("escalation_exit_guard", {"approval": "escalation_decision"}))
    else:
        guards = _guards_for(ctx, src, to_state)
    stamp = f"{src}->{to_state}@{at}"
    fix = _open_approval(doc, "regression_fix") if _regression_fix_needed(doc, src, to_state) else None
    if fix and not fix.get("for_later"):
        fix["consumed_by"] = stamp
    for action in {g["approval"] for g in guards if "approval" in g}:
        for a in doc.get("approvals", []):          # consume the oldest unconsumed matching approval
            if a.get("action") == action and not a.get("consumed_by") and not a.get("for_later"):
                a["consumed_by"] = stamp
                break
    rep = doc.setdefault("repair", {"attempt_count": 0, "attempt_history": []})
    hist = rep.setdefault("attempt_history", [])
    open_try = next((h for h in reversed(hist) if h.get("outcome") == "IN_PROGRESS"), None)
    if open_try and to_state == "FAILURE_TRIAGE":     # B125: the attempt did not clear the failure
        open_try["outcome"] = "STILL_FAILING"
    elif open_try and to_state in ("QUALITY_GATE", "COMMIT_PR"):
        open_try["outcome"] = "FIXED"
    if src == "FAILURE_TRIAGE" and to_state == "IMPLEMENTATION" and \
            rep.get("classification") in ("AUTOMATION", "CODE_UNDER_CHANGE"):
        # B125: one repair attempt per entry into the loop; the guard (count < cap) was checked before this
        track = "dev" if rep["classification"] == "CODE_UNDER_CHANGE" else "sdet"
        key = "dev_attempt_count" if track == "dev" else "attempt_count"
        rep[key] = int(rep.get(key) or 0) + 1
        tri = rep.get("triage") or {}
        hist.append({"attempt": rep[key], "track": track, "hypothesis": tri.get("hypothesis") or note or "",
                     "evidence_refs": tri.get("evidence_refs") or [], "changed_files": [], "outcome": "IN_PROGRESS",
                     "started_at": at})
        res.summary += f"; repair attempt {rep[key]} ({track})"
    if to_state == "FAILURE_TRIAGE":                  # each triage classifies its own failure (TRN-005 note)
        stale = rep.get("classification")
        if stale:
            rep["classification"] = ""
            res.summary += f"; cleared repair.classification {stale}"
    doc["current_state"] = to_state
    side = p.with_name(p.name + ".sha256")
    from .audit import append_or_restore, snapshot
    saved = snapshot([p, side])
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    stamp_manifest(manifest_path)
    err = append_or_restore(manifest_path, "transition", f"{src} -> {to_state}", saved)
    if err:
        res.add("AUD-001", BLOCK, f"audit log could not be written: {err}")
        return res.finish()
    res.summary += f"; applied {src} -> {to_state}"
    from . import usage
    hint = usage.compact_hint(manifest_path)
    if hint:
        res.add("USE-013", WARN, hint)
        res.summary += "; " + hint
    return res


def walk(manifest_path: str, to_state: str, note: str = "") -> Result:
    """Move along the default path to `to_state` one state at a time (B98): every state's own guards and exit gates
    are checked exactly as if each move were typed. Stops at the first move that does not pass. Saves the hand-typed
    IMPLEMENTATION -> DETERMINISTIC_VALIDATION -> UNIT_INTEGRATION_TEST -> IMPLEMENTATION_REVIEW after a review fix."""
    res = Result("manifest-walk", inputs={"manifest": manifest_path, "to": to_state})
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Result.not_run("manifest-walk", f"cannot read manifest: {e}")
    ctx = Ctx(doc)
    hops, cur = [], doc.get("current_state")
    while cur != to_state and len(hops) < len(ctx.order):
        cur = ctx.default_next(cur) if cur else None
        if not cur:
            break
        hops.append(cur)
    if not hops or hops[-1] != to_state:
        res.add("TRN-008", BLOCK, f"{to_state} is not on the default path from {doc.get('current_state')}",
                remediation="move one state at a time with --to <state> --apply")
        return res.finish()
    done = []
    for i, hop in enumerate(hops):
        one = apply(manifest_path, hop, note if i == 0 else f"walk to {to_state}" + (f": {note}" if note else ""))
        for f in one.findings:
            if f.severity != INFO:
                res.findings.append(f)
        if one.status != "PASS":
            res.summary = f"stopped at {hop}: {one.summary}" + (f"; moved {' -> '.join(done)}" if done else "")
            res.status = "FAIL"
            return res
        done.append(hop)
    res.finish()
    res.summary += f"; walked {doc.get('current_state')} -> {' -> '.join(done)}"
    return res
