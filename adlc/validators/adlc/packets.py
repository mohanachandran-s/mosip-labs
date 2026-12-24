"""Specialist packets are the hand-off. A missing packet is a chat dump waiting to happen.

  Called from `manifest --to`. Not a standalone CLI.

  PKT-001  required packets/<STATE>.md missing or empty before the next specialist
  PKT-002  packet looks like a core/report dump (same bar as USE-008)
  PKT-003  FRESH_CONTEXT_REVIEW -> next: both reviewer context ids must be set and different
  REP-001  bug-fix IMPLEMENTATION_PLAN: evidence/reproduction.json missing or unreadable
  REP-002  reproduction.json exit_code is 0 (the base run must FAIL)
  DEPSEC-001  feature/dependency-upgrade review: evidence/dependency-security.json missing
  DEPSEC-002  dependency-security record exit_code is not 0 (no attributed exception)
  SYS-001  leaving SYSTEM_TEST_EXECUTION: no evidence/system-tests[-<suite>].json, or one is not a adlc run record
  SYS-002  no system-test record ran (cwd) inside a system-test suite the module declares (.adlc/module.yaml)
  SYS-003  the change touches a UI project (stack.node_projects) and no record ran inside a UI test project
  SYS-004  (INFO) no task repository declares system-test projects; the suite is not checked
  SYS-005  (WARN) a system-test record has a non-zero exit code (triage into defects before the PR)
  SYS-006  SYSTEM_TEST_EXECUTION -> FAILURE_TRIAGE with no failed system-test record: nothing to triage

B124: going to FAILURE_TRIAGE needs a failed system-tests record (the failure to triage), not one inside the suite:
a stack that does not build or start fails before any suite runs, and triage is how it gets fixed.
  REG-007  code task QUALITY_GATE -> COMMIT_PR: no passing evidence/full-regression*.json (`adlc regression --out`),
           or one without report hashes / commit, comparing a report with itself, or run at another commit
  REG-008  no passing full-regression record whose candidate report is inside a declared system-test suite
  PLN-001  (WARN) leaving IMPLEMENTATION_PLAN: two or more batches before the last make a full test-suite run their
           exit; targeted runs per batch, the full suite once at the end (I120)
  PKT-004  code task leaving a specialist state: packets/<STATE>.md does not name an ADLC Framework specialist (agent, context_id)
  RLB-001  AUTHORIZED_DEPLOYMENT: rollback_plan_ref is missing, outside the task, or does not name the environment, the steps, and the previous image or version
  PDT-001  leaving POST_DEPLOYMENT_VALIDATION: evidence/post-deploy.json is missing or not a passing adlc run record

What stays honour-system: a record with every field could still be typed by hand, and a packet can name an agent that
did not run. These rules make a skipped suite or state explicit and visible in review; they do not prove a run happened.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import javalevel, proportion, review_round, systest, upgrade
from .result import BLOCK, INFO, WARN, Result
from .usage import DUMP_RX, load_budget

DEPSEC_TYPES = {"feature", "dependency-upgrade", "dependency-upgrade-fast", "service-consolidation"}   # a merge changes the poms (B162)
# states whose specialist writes packets/<STATE>.md on the way out (code task types)
SPECIALIST_STATES = ("REQUIREMENT_ANALYSIS", "ACCEPTANCE_REVIEW", "IMPACT_ANALYSIS", "TESTCASE_DESIGN", "TESTCASE_REVIEW")
APPROVAL_FIELDS = ("approver", "reason", "scope", "timestamp")

# to_state -> packet that must already be on disk (written by the specialist we are leaving)
PACKET_FOR = {
    "IMPLEMENTATION_REVIEW": "IMPLEMENTATION",
    "FRESH_CONTEXT_REVIEW": "FRESH_CONTEXT_REVIEW",  # source-only packet for review 2
    "SYSTEM_TEST_EXECUTION": "IMPLEMENTATION",
}



def siblings(folder: Path, state: str) -> list[Path]:
    """B158: `<STATE>-*.md` next to a packet, matched case-sensitively. Path.glob is case-insensitive on Windows, so
    `DESIGN-*.md` also took a designer's working `design-part-*.md` files into the USE-007 / PKT-001 size."""
    try:
        return sorted(p for p in folder.iterdir()
                      if p.is_file() and p.name.startswith(f"{state}-") and p.name.endswith(".md"))
    except OSError:
        return []

def packet_path(manifest_path: str, state: str) -> Path:
    return Path(manifest_path).resolve().parent / "packets" / f"{state}.md"


def _require_packet(manifest_path: str, need: str, doc: dict, res: Result, *, why: str) -> None:
    path = packet_path(manifest_path, need)
    if not path.is_file() or path.stat().st_size == 0:
        res.add("PKT-001", BLOCK, f"{why} needs packets/{need}.md (ACs, paths, FAIL findings — not the chat)",
                path=str(path), remediation=f"write the packet under {path.parent}")
        return
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        res.add("PKT-001", BLOCK, f"cannot read packets/{need}.md: {e}", path=str(path))
        return
    recorded = ((doc.get("packets") or {}).get(need) or {}).get("sha256")
    if recorded:
        import hashlib
        body = text.split("\n## Orchestrator notes", 1)[0]
        if hashlib.sha256(body.encode("utf-8")).hexdigest() != recorded:
            res.add("PKT-006", BLOCK, f"packets/{need}.md changed after hand-back", path=str(path),
                    remediation="put later edits under ## Orchestrator notes, or submit the packet again")
    cap = load_budget(doc).get("packet_max_chars", 20000)
    extra = 0
    for sib in siblings(path.parent, need):
        if "decisions" in sib.parts:
            continue
        try:
            extra += len(sib.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    total = len(text) + extra
    if total > cap:
        res.add("PKT-001", BLOCK, f"packets/{need}.md and {need}-*.md are {total} chars (max {cap})", path=str(path))
    if DUMP_RX.search(text) or (len(text) > 8000 and "principles.md" in text):
        res.add("PKT-002", BLOCK, f"packets/{need}.md looks like a core/report dump", path=str(path))


def _require_reproduction(manifest_path: str, res: Result) -> None:
    path = Path(manifest_path).resolve().parent / "evidence" / "reproduction.json"
    if not path.is_file() or path.stat().st_size == 0:
        res.add("REP-001", BLOCK,
                "IMPLEMENTATION_PLAN (bug-fix) needs evidence/reproduction.json "
                "(adlc run of the failing test on the base; exit_code != 0)",
                path=str(path), remediation="run the new test on the base via adlc run; keep the failing record")
        return
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        res.add("REP-001", BLOCK, f"cannot read evidence/reproduction.json: {e}", path=str(path))
        return
    if not rec.get("command"):
        res.add("REP-001", BLOCK, "reproduction.json missing command", path=str(path))
        return
    if rec.get("exit_code") in (None, 0, "0"):
        res.add("REP-002", BLOCK, "reproduction.json exit_code is 0 (the base run must FAIL)", path=str(path))


def _has_exception(doc: dict, gate: str) -> bool:
    from .exceptions import live
    from .manifest import foreign
    return any(e.get("gate") == gate and all(e.get(k) for k in APPROVAL_FIELDS) and not e.get("test_ids")
               and not e.get("removed_at") and not foreign(e) and live(e, doc)
               for e in doc.get("exceptions") or [])


def _require_depsec(manifest_path: str, doc: dict, res: Result) -> None:
    if (doc.get("task_type") or "") not in DEPSEC_TYPES:
        return
    if _has_exception(doc, "dependency_security"):
        return
    path = Path(manifest_path).resolve().parent / "evidence" / "dependency-security.json"
    if not path.is_file() or path.stat().st_size == 0:
        res.add("DEPSEC-001", BLOCK,
                "IMPLEMENTATION_REVIEW needs evidence/dependency-security.json "
                "(adlc run of the module-named scanner; do not invent one)",
                path=str(path), remediation="scan base and branch with the module's scanner (none named: ask the person, "
                "core/tools.yaml dependency_scanner), then adlc run --out <that file> -- adlc deps compare "
                "--base <task>/evidence/scans/base.json --branch <task>/evidence/scans/branch.json")
        return
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        res.add("DEPSEC-001", BLOCK, f"cannot read evidence/dependency-security.json: {e}", path=str(path))
        return
    if not rec.get("command"):
        res.add("DEPSEC-001", BLOCK, "dependency-security.json missing command", path=str(path))
        return
    if rec.get("exit_code") not in (0, "0"):
        res.add("DEPSEC-002", BLOCK, "dependency-security.json exit_code is not 0 (scanner must pass, or record an exception)",
                path=str(path), remediation="a new finding this version brings: use a fixed version, or "
                + upgrade.WIDEN_FIX if upgrade.is_fast(doc) else "")


def _require_rollback(manifest_path: str, doc: dict, res: Result) -> None:
    release = doc.get("release") or {}
    rel = str(release.get("rollback_plan_ref") or "").strip().replace("\\", "/")
    env = str(release.get("environment") or "").strip()
    root = Path(manifest_path).resolve().parent
    path = (root / rel).resolve() if rel else None
    inside = bool(path) and (path == root or root in path.parents) and ".." not in Path(rel).parts and not Path(rel).is_absolute()
    if not inside or not path.is_file():
        res.add("RLB-001", BLOCK, "release.rollback_plan_ref must be a file inside the task",
                remediation="write packets/rollback.md with the environment and the rollback steps, and point rollback_plan_ref at it")
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    previous = _previous_version(text)
    if "rollback" not in text.lower() or (env and env not in text) or not previous:
        res.add("RLB-001", BLOCK, f"{rel} must name the environment, the rollback steps, and the previous image or version",
                path=str(path),
                remediation="add a line `previous: <image:tag|version|commit>` for the version this deploy restores")


def _previous_version(text: str) -> str:
    """A `previous:` or `restore:` line whose value is an image tag, a dotted version, or a commit."""
    for match in re.finditer(r"(?im)^[ \t]*(?:previous|restore)[ \t]*[:=][ \t]*(\S+)\s*$", text):
        token = match.group(1).strip()
        if re.fullmatch(r"[0-9a-f]{7,40}", token, re.I):
            return token
        if re.search(r"\d+\.\d+", token) or (":" in token and re.search(r"\d", token)):
            return token
    return ""


def _require_post_deploy(manifest_path: str, res: Result) -> None:
    path = Path(manifest_path).resolve().parent / "evidence" / "post-deploy.json"
    if not path.is_file():
        res.add("PDT-001", BLOCK, "leaving POST_DEPLOYMENT_VALIDATION needs evidence/post-deploy.json",
                path=str(path),
                remediation="adlc run --repo <deployed checkout> --kind system --out <task>/evidence/post-deploy.json -- <smoke suite>")
        return
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        res.add("PDT-001", BLOCK, f"cannot read evidence/post-deploy.json: {e}", path=str(path))
        return
    missing = systest.missing_run_fields(rec) if isinstance(rec, dict) else list(systest.RUN_FIELDS)
    if missing or rec.get("exit_code") not in (0, "0"):
        res.add("PDT-001", BLOCK, "post-deploy.json must be a passing adlc run of the smoke suite on the deployed commit",
                path=str(path), remediation="record the smoke run with adlc run; a hand-written PASS does not count")


def _require_system_tests(manifest_path: str, doc: dict, res: Result, to_triage: bool = False) -> None:
    if _has_exception(doc, "system_tests"):
        return
    folder = Path(manifest_path).resolve().parent / "evidence"
    files = sorted(folder.glob("system-tests*.json")) if folder.is_dir() else []
    if not files:
        res.add("SYS-001", BLOCK,
                "leaving SYSTEM_TEST_EXECUTION needs evidence/system-tests[-<suite>].json "
                "(adlc run on the branch build; stamp is not a run)", path=str(folder),
                remediation="python -m adlc run --repo <module>/<suite> --out <task>/evidence/system-tests-<suite>.json -- <suite>")
        return
    records = []
    for f in files:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            res.add("SYS-001", BLOCK, f"cannot read evidence/{f.name}: {e}", path=str(f))
            continue
        missing = systest.missing_run_fields(rec) if isinstance(rec, dict) else list(systest.RUN_FIELDS)
        if missing:
            res.add("SYS-001", BLOCK, f"evidence/{f.name} is not a adlc run record (missing {', '.join(missing)})",
                    path=str(f), remediation="record the suite with adlc run; do not write the file by hand")
            continue
        if rec.get("exit_code") not in (0, "0"):
            res.add("SYS-005", WARN, f"evidence/{f.name}: exit_code {rec.get('exit_code')}; every failure needs a "
                    "triaged defects entry (MAN-014) before the PR", path=str(f))
        records.append(rec)
    if not records:
        return
    if to_triage:
        if not any(r.get("exit_code") not in (0, "0") for r in records):
            res.add("SYS-006", BLOCK, "FAILURE_TRIAGE needs a failed system-tests record to triage; every record passed",
                    path=str(folder), remediation="continue to QUALITY_GATE, or record the failing run with adlc run")
        return
    stack = systest.module_stack(doc)
    if not stack["system"]:
        res.add("SYS-004", INFO, "no task repository declares system-test projects in .adlc/module.yaml; "
                "suite not checked", path=str(folder))
        return
    if not any(systest.ran_in(r, root, p) for r in records for root, p in stack["system"]):
        names = ", ".join(sorted({p for _, p in stack["system"]}))
        res.add("SYS-002", BLOCK, f"no system-test record ran inside a system-test suite of the module ({names}); "
                "a unit/jest run or a hand-made check is not a system test", path=str(folder),
                remediation="adlc run --repo <module>/<suite> --out <task>/evidence/system-tests-<suite>.json -- <suite command>")
        return
    approved = (doc.get("scope") or {}).get("approved_paths") or []
    ui_change = [p for _, p in stack["node"] if systest.touches(approved, p)]
    if stack["ui"] and ui_change and not any(systest.ran_in(r, root, p) for r in records for root, p in stack["ui"]):
        res.add("SYS-003", BLOCK, f"the change touches {', '.join(ui_change)} but no record ran inside a UI test project "
                f"({', '.join(sorted({p for _, p in stack['ui']}))})", path=str(folder),
                remediation="adlc run --repo <module>/<ui suite> --out <task>/evidence/system-tests-ui.json -- <UI suite>")


def _require_branch_env(manifest_path: str, res: Result) -> None:
    from . import branch_env
    res.findings.extend(f for f in branch_env.run(manifest_path).findings if f.severity == BLOCK and not f.approved_by)


def _records(folder: Path, pattern: str) -> list[dict]:
    out = []
    for p in sorted(folder.glob(pattern)):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def _require_full_regression(manifest_path: str, doc: dict, res: Result) -> None:
    if (doc.get("task_type") or "") not in systest.CODE_TYPES and not upgrade.is_fast(doc):
        return
    if _has_exception(doc, "full_regression"):
        return
    folder = Path(manifest_path).resolve().parent / "evidence"
    records = [r for r in _records(folder, "full-regression*.json")
               if isinstance(r, dict) and r.get("validator") == "full-regression"] if folder.is_dir() else []
    if not records:
        res.add("REG-007", BLOCK, "COMMIT_PR needs evidence/full-regression*.json from `adlc regression --out` "
                "(base vs branch); the gate stamp is not a run", path=str(folder),
                remediation="adlc regression --baseline <base report> --candidate <branch report> "
                            "--out <task>/evidence/full-regression[-<suite>].json")
        return
    good = []
    for r in records:
        inp = r.get("inputs") or {}
        cand = inp.get("candidate", "?")
        if r.get("status") != "PASS":
            res.add("REG-007", BLOCK, f"full-regression record is {r.get('status')}: {cand}", path=str(folder))
        elif systest.stale_reason(inp):
            res.add("REG-007", BLOCK, f"full-regression record for {cand} {systest.stale_reason(inp)}; "
                    "rerun `adlc regression --out` on the current branch", path=str(folder))
        else:
            good.append(r)
    stack = systest.module_stack(doc)
    if stack["system"] and not any(systest.compared(r, root, p) for r in good for root, p in stack["system"]):
        names = ", ".join(sorted({p for _, p in stack["system"]}))
        res.add("REG-008", BLOCK, f"no passing full-regression record compares a system-test suite of the module "
                f"({names}); unit-suite regression alone is not full_regression", path=str(folder))


def _known_agents() -> set[str]:
    root = Path(__file__).resolve().parents[2] / "agents"
    return {p.stem.lower() for p in root.rglob("*.md")} - {"orchestrator"}


def _require_specialist_packet(manifest_path: str, state: str, doc: dict, res: Result) -> None:
    if (doc.get("task_type") or "") not in systest.CODE_TYPES:
        return
    before = len(res.findings)
    _require_packet(manifest_path, state, doc, res, why=f"leaving {state}")
    if len(res.findings) > before:
        return
    text = packet_path(manifest_path, state).read_text(encoding="utf-8", errors="replace")
    agent = re.search(r"(?im)^\s*agent:\s*(\S+)", text)
    ctx = re.search(r"(?im)^\s*context_id:\s*(\S.*)$", text)
    # adlc-<agent>, adlc:<role>:<agent> or the bare contract name
    name = re.sub(r"^(adlc[-:])?([\w-]+:)?", "", agent.group(1).strip().lower()) if agent else ""
    known = _known_agents()                     # empty only when validators run without the core's agents/
    if not ctx or name in ("", "orchestrator") or (known and name not in known):
        res.add("PKT-004", BLOCK, f"packets/{state}.md must name the specialist that did {state}: `agent:` one of "
                "the ADLC Framework agents (not the orchestrator) and `context_id:`", path=str(packet_path(manifest_path, state)),
                remediation=f"delegate {state} to its agent; it writes the packet")


def require_threat_review(manifest_path: str, doc: dict, res: Result, to_state: str) -> None:
    """PKT-005: `packets/THREAT_REVIEW.md` by the security-engineer, before tests and code for untrusted input."""
    if _has_exception(doc, "threat_review"):
        return
    path = packet_path(manifest_path, "THREAT_REVIEW")
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    agent = re.search(r"(?im)^\s*agent:\s*(\S+)", text)
    name = re.sub(r"^(adlc[-:])?([\w-]+:)?", "", agent.group(1).strip().lower()) if agent else ""
    if name != "security-engineer" or not re.search(r"(?im)^\s*context_id:\s*\S", text):
        res.add("PKT-005", BLOCK, f"{to_state}: the change parses untrusted input (requirements.untrusted_input): "
                "packets/THREAT_REVIEW.md by the security-engineer (`agent:`, `context_id:`) comes before test design",
                path=str(path), remediation="delegate the threat review (agents/security/security-engineer.md); limits it finds become ACs")


def _open_questions(manifest_path: str, doc: dict, res: Result) -> None:
    """Each bullet under `## Open questions` needs a decision whose key or value quotes it."""
    path = packet_path(manifest_path, "IMPACT_ANALYSIS")
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    section = re.search(r"(?m)^## Open questions\s*\n(.*?)(?=^## |\Z)", text, re.S)
    if not section:
        return
    questions = [ln.strip()[2:].strip() for ln in section.group(1).splitlines()
                 if ln.strip().startswith(("- ", "* "))]
    recorded = " ".join(f"{d.get('key', '')} {d.get('value', '')}" for d in doc.get("decisions") or []).lower()
    missing = [q for q in questions if q.lower() not in recorded]
    if missing:
        res.add("PKT-007", BLOCK, f"{len(missing)} open question(s) have no decision, first: {missing[0][:120]}",
                path=str(path), remediation="adlc decision add --key <question> --value <answer> --by <person>")


def _baseline_bases(doc: dict) -> list[str]:
    scope = doc.get("scope") or {}
    bases = [scope["base_commit"]] if scope.get("base_commit") else []
    for entry in scope.get("repositories") or []:
        for key in ("baseline_commit", "base_commit"):
            if isinstance(entry, dict) and entry.get(key):
                bases.append(entry[key])
    return bases


def _baseline_unit(manifest_path: str, doc: dict, res: Result) -> None:
    path = Path(manifest_path).resolve().parent / "evidence" / "baseline-unit.json"
    if not path.is_file():
        repos = [e.get("path") for e in (doc.get("scope") or {}).get("repositories") or []
                 if isinstance(e, dict) and e.get("path")]
        bases = _baseline_bases(doc)
        from . import baseline
        hit = baseline.reuse(manifest_path, bases, repos[0]) if bases and repos else None
        if hit:
            res.add("BLN-002", INFO, f"baseline taken from {hit[0].parent.parent.name}/{hit[0].name}, a passing full "
                                     f"unit run of {hit[1]} as the base commit; not re-run (I155)", path=str(path))
    if not path.is_file():
        res.add("BLN-001", BLOCK, "refactor needs evidence/baseline-unit.json recorded on the base commit "
                "(no earlier passing full unit run in this workspace tested the same files; I155)",
                remediation="adlc run --role baseline --kind unit --out <task>/evidence/baseline-unit.json -- <unit tests>")
        return
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        res.add("BLN-001", BLOCK, f"cannot read baseline-unit.json: {e}")
        return
    if rec.get("kind") not in (None, "", "unit"):
        res.add("BLN-001", BLOCK, f"baseline-unit.json kind is {rec.get('kind')!r}; it must be a unit run",
                remediation="adlc run --role baseline --kind unit --out <task>/evidence/baseline-unit.json -- <unit tests>")
    if rec.get("exit_code") not in (0, "0"):
        res.add("BLN-001", BLOCK, "baseline-unit.json did not pass")
    else:
        cases = rec.get("cases")
        if cases is None and rec.get("log"):
            # a record from before B159 has no `cases`: count from its log, so it need not be re-run
            from .evidence import case_counts
            cases = case_counts(Path(rec["log"]), None) if Path(rec["log"]).is_file() else None
        if cases is not None and not cases.get("total"):
            res.add("BLN-001", BLOCK, "baseline-unit.json ran 0 tests (B159)",
                    remediation="re-run the baseline so the log shows `Tests run: N`")
    bases = _baseline_bases(doc)
    commit = rec.get("commit") or ""
    # B212: a short base hash (8226a8eb8c) names the same commit as the record's full id
    if bases and commit and not any(commit.lower().startswith(b.lower()) or b.lower().startswith(commit.lower())
                                    for b in bases if len(b) >= 7):
        res.add("BLN-001", BLOCK, f"baseline-unit.json commit {commit[:12]} is not the base commit")


def enforce(manifest_path: str, to_state: str, doc: dict, res: Result) -> None:
    src = doc.get("current_state")
    if src == "IMPACT_ANALYSIS":
        _open_questions(manifest_path, doc, res)
        proportion.check_impact(packet_path(manifest_path, "IMPACT_ANALYSIS"), doc, res)      # I166
    if to_state == "IMPLEMENTATION" and (doc.get("task_type") or "") in systest.BEHAVIOUR_PRESERVING:
        _baseline_unit(manifest_path, doc, res)
    if src == "DESIGN":
        _require_packet(manifest_path, "DESIGN", doc, res, why="leaving DESIGN")
        proportion.check_design(packet_path(manifest_path, "DESIGN"), doc, res)                # I166
    if src == "IMPLEMENTATION_PLAN":
        _plan_test_cadence(manifest_path, res)
        if (doc.get("task_type") or "") == review_round.TASK_TYPE:
            review_round.check_start(doc, res)
    if src in SPECIALIST_STATES:
        _require_specialist_packet(manifest_path, src, doc, res)
    javalevel.enforce(manifest_path, src, to_state, doc, res)
    fast = upgrade.is_fast(doc)
    if fast:
        upgrade.enforce(src, to_state, doc, res)
        if src == "IMPLEMENTATION_PLAN":
            _require_packet(manifest_path, "IMPLEMENTATION_PLAN", doc, res, why="leaving IMPLEMENTATION_PLAN")
    # I174: a fast upgrade that cannot change what ships has nothing for the system suite to test
    smoke = upgrade.smoke_needed(doc) if fast and (src == "SYSTEM_TEST_EXECUTION" or to_state == "COMMIT_PR") else not fast
    if src == "SYSTEM_TEST_EXECUTION" and smoke:
        _require_system_tests(manifest_path, doc, res, to_triage=to_state == "FAILURE_TRIAGE")
    if src == "QUALITY_GATE" and to_state == "COMMIT_PR" and smoke:
        if fast:                        # the change may have become a runtime one after SYSTEM_TEST_EXECUTION
            _require_system_tests(manifest_path, doc, res)
            _require_branch_env(manifest_path, res)
        _require_full_regression(manifest_path, doc, res)
    if src == "QUALITY_GATE" and to_state == "COMMIT_PR":
        if (doc.get("task_type") or "") == review_round.TASK_TYPE:
            review_round.check_done(doc, res)
            if review_round.needs_system_tests(doc):
                _require_system_tests(manifest_path, doc, res)
    task_type = doc.get("task_type") or ""
    if to_state == "IMPLEMENTATION_PLAN" and task_type == "bug-fix":
        _require_reproduction(manifest_path, res)
    if to_state == "IMPLEMENTATION" and task_type == "bug-fix-fast":
        _require_reproduction(manifest_path, res)
    if to_state == "IMPLEMENTATION_REVIEW":
        _require_depsec(manifest_path, doc, res)
    if to_state == "AUTHORIZED_DEPLOYMENT":
        _require_rollback(manifest_path, doc, res)
    if src == "POST_DEPLOYMENT_VALIDATION":
        _require_post_deploy(manifest_path, res)
    if to_state == "SYSTEM_TEST_EXECUTION" and src != "FRESH_CONTEXT_REVIEW":
        return  # environment retry / illegal edge: packet already consumed or transition will fail anyway
    need = PACKET_FOR.get(to_state)
    if not need:
        return
    _require_packet(manifest_path, need, doc, res, why=to_state)
    if to_state == "SYSTEM_TEST_EXECUTION":
        reviewers = (doc.get("reviews") or {}).get("reviewers") or {}
        a, b = reviewers.get("implementation_review"), reviewers.get("fresh_context_review")
        if not a or not b:
            res.add("PKT-003", BLOCK, "SYSTEM_TEST_EXECUTION needs reviews.reviewers for both reviews (different context ids)")
        elif a.lower() == b.lower():
            res.add("PKT-003", BLOCK, "fresh-context reviewer context_id matches review 1 (MAN-011 / new chat)")


FULL_RUN = re.compile(r"(?i)\bfull[- ](?:test[- ])?suite\b|\bwhole (?:test )?suite\b|\bfull[- ]regression\b"
                      r"|\bfull-[A-Za-z0-9]+\.json\b|\ball (?:unit )?tests\b")
BATCH_HEAD = re.compile(r"(?m)^(#{2,6}) +(.*)$")


def plan_batches(text: str) -> list[tuple[str, bool]]:
    """(heading, names a full-suite run) per batch section of an implementation plan: a `### A.` / `### 3)` heading
    (level 3 or deeper), or any heading that starts with "Batch"."""
    heads = list(BATCH_HEAD.finditer(text))
    out = []
    for i, m in enumerate(heads):
        level, title = len(m.group(1)), m.group(2).strip()
        is_batch = title.lower().startswith("batch") or (level >= 3 and re.match(r"[A-Z0-9]{1,2}[.):]\s", title))
        if not is_batch:
            continue
        body = text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        out.append((title, bool(FULL_RUN.search(body))))
    return out


def _plan_test_cadence(manifest_path: str, res: Result) -> None:
    """I120: HOTLIST-INTO-ADMIN's plan made "full suite, 0 new failures" every batch's exit, so each batch ran the
    whole suite (8-18 min, plus re-runs). quality-gates.yaml: targeted runs while iterating, full_regression once
    before commit. A warning, not a block: a batch that changes shared code may need its own full run."""
    plan = Path(manifest_path).parent / "packets" / "IMPLEMENTATION_PLAN.md"
    try:
        batches = plan_batches(plan.read_text(encoding="utf-8"))
    except OSError:
        return
    early = [title for title, full in batches[:-1] if full]
    if len(batches) >= 3 and len(early) >= 2:
        names = ", ".join(t.split(" ", 1)[0].rstrip(".):") for t in early)
        res.add("PLN-001", WARN, f"the plan runs the full test suite in {len(early)} of {len(batches)} batches before "
                                 f"the last ({names}); each full run is minutes the person waits",
                path="packets/IMPLEMENTATION_PLAN.md",
                remediation="per batch, the targeted tests and context tests; the full suite once after the last "
                            "batch (unit_tests / full_regression read it), and after a batch that changes shared code "
                            "(security filters, exception handling, serialization, configuration loading) only")


def _keep_round(dest: Path, new_text: str) -> str:
    """B138: a second `adlc fresh-review` (after a repair) overwrote the first round's packet, findings F-1..F-5
    and the reviewer's notes with it. Keep the old one under packets/history/ (out of the new reviewer's packet)."""
    if not dest.is_file():
        return ""
    old = dest.read_text(encoding="utf-8", errors="replace")
    if old == new_text:
        return ""
    from datetime import datetime, timezone
    stamp = datetime.fromtimestamp(dest.stat().st_mtime, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    hist = dest.parent / "history"
    hist.mkdir(exist_ok=True)
    target = hist / f"{dest.stem}-{stamp}{dest.suffix}"
    n = 1
    while target.exists():
        n += 1
        target = hist / f"{dest.stem}-{stamp}-{n}{dest.suffix}"
    target.write_text(old, encoding="utf-8")
    return f"packets/history/{target.name}"


def build_fresh(manifest_path: str) -> Result:
    """Write the fresh-review packet from the finding ids and a diff stat, without resolution prose."""
    res = Result("fresh-review", inputs={"manifest": manifest_path})
    doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    rows = ((doc.get("reviews") or {}).get("findings") or {}).get("implementation_review") or []
    lines = ["# Fresh context review", "", "Findings:"]
    for row in rows:
        text = " ".join(str(row.get("text") or row.get("id") or "").split())
        if re.search(r"(?i)\bresol", text):
            text = str(row.get("id") or "")
        lines.append(f"- {row.get('id', '?')}: {text}")
    if not rows:
        lines.append("- (no implementation_review findings recorded)")
    from .review_round import review_base, review_scope
    lines += review_scope(doc)                       # I180: a review round's reviewers read the round, not the branch
    repos = [(entry.get("path") or "", review_base(doc, entry.get("path") or ""))
             for entry in (doc.get("scope") or {}).get("repositories") or []]
    repos = [(path, base) for path, base in repos if path and base]
    lines += ["", "Diff stat" + (f" (against {repos[0][1][:12]}; the working tree included):" if repos else ":")]
    if not repos:
        lines.append("(no base commit recorded: name it with `adlc scope set --base <commit>`)")
    # B184: a 1000-file merge gave a 116k-char --stat, over packet_max_chars, so PKT-001 blocked the packet this
    # command writes. Each repository's stat gets an equal share of half the cap; past it, a per-folder summary.
    room = max(2000, load_budget(doc).get("packet_max_chars", 20000) // 2 // max(1, len(repos)))
    for path, base in repos:
        lines.append(_diff_stat(path, base, room))
    dest = packet_path(manifest_path, "FRESH_CONTEXT_REVIEW")
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    kept = _keep_round(dest, text)
    dest.write_text(text, encoding="utf-8")
    res.add("PKT-008", INFO, f"wrote {dest.name} without resolution prose"
            + (f"; the previous round is kept as {kept}" if kept else ""))
    return res.finish()


def _diff_stat(path: str, base: str, room: int) -> str:
    """`git diff --stat` when it fits in `room` chars; else the totals and the changed-file share per folder."""
    from .gitio import git
    try:
        full = git(path, "diff", "--stat", base).strip() or "(empty)"
        if len(full) <= room:
            return full
        total = git(path, "diff", "--shortstat", base).strip()
        folders = git(path, "diff", "--dirstat=files,1,cumulative", base).rstrip().splitlines()
    except (RuntimeError, OSError) as e:
        return str(e)
    out = [f"(full --stat is {len(full)} chars, over {room}; summarised per folder: share of changed files)", total]
    used = sum(len(x) + 1 for x in out) + 120
    for i, row in enumerate(folders):
        if used + len(row) + 1 > room:
            out.append(f"... {len(folders) - i} more folders")
            break
        out.append(row)
        used += len(row) + 1
    out.append(f"Full list: git -C <repo> diff --stat {base}")
    return "\n".join(out)


def prefetch(manifest_path: str, urls: list[str]) -> Result:
    """Save reference pages under packets/refs so a read-only design specialist does not infer them."""
    import urllib.error
    import urllib.request
    res = Result("refs", inputs={"manifest": manifest_path, "urls": urls})
    dest = Path(manifest_path).resolve().parent / "packets" / "refs"
    dest.mkdir(parents=True, exist_ok=True)
    if not urls:
        res.add("REF-001", BLOCK, "pass --url https://...")
        return res.finish()
    for url in urls:
        if not url.startswith("https://"):
            res.add("REF-001", BLOCK, f"refusing non-https ref {url}")
            continue
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", url)[:120]
        try:
            with urllib.request.urlopen(url, timeout=20) as handle:
                data = handle.read(1_000_000)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            res.add("REF-002", WARN, f"{url}: {e}")
            continue
        (dest / name).write_bytes(data)
        res.add("REF-003", INFO, f"wrote packets/refs/{name}")
    return res.finish()
