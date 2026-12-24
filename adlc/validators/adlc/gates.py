"""`adlc gates refresh`: re-run every gate a command decides and record what it returned on the task manifest.

Replaces per-task scripts (PP-PYSDK's repair4_gates.py set gates to PASS by hand). A status here only ever comes from a run:
  GAT-001  a validator gate: re-run on the task's repository (validators read the manifest for repo and base)
  GAT-002  a gate is not PASS after the refresh                                                            BLOCK
  GAT-003  not refreshed: a review, human or environment-bound gate; says who or what produces it           INFO
  GAT-004  the task has no repository path or base to run against                                           BLOCK
  GAT-005  a gate is not PASS, but a person recorded an open exception for it (B68): shown as EXCEPTED        INFO
  GAT-006  a recorded PASS is kept: the checkout holds work that is not this task's (B143)                   WARN

Evidence gates (build, unit_tests, component_tests, dependency_security, system_tests) re-check their `adlc run` records,
so a record made before the repair is stale. `--rerun` executes the recorded command again first, one command at a time;
never for system tests, which use a shared environment. Read-only gates then run together. deterministic_validation
runs after the checks it reads. Each run is stored at <task>/evidence/gates/<gate>.json.
A gate recorded NOT_APPLICABLE stays as it is: that is a decision, not a result.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import (branch, branch_env, change_scope, ci_coverage, coding_standards, dco, defect_reports, evidence, integration, manifest, migration,
               onboarding, requirement_clarity, requirement_fit, robustness, secrets_scan, systest, test_integrity,
               traceability)
from .freshness import BOUND, PUSH, branch_head, checkout_heads, digest, tree_name
from .version import current as version_current
from .gitio import changed_files, changed_or_wide, head, rename_sources
from .result import BLOCK, INFO, WARN, Result

def _token_budget(manifest_path: str) -> Result:
    from . import usage
    return usage.report(manifest_path, [])


REPO_LESS = {
    "token_budget": _token_budget,
    "requirement_clarity": requirement_clarity.run,
    "integration_disposition": integration.disposition,
    "dependencies_merged": integration.dependencies,
    "branch_environment": branch_env.run,
    "defect_reports": defect_reports.run,
    "traceability": traceability.run,
    "ci_coverage": ci_coverage.run,
    "onboarding_discovery": onboarding.discovery_gate,
    "onboarding_baseline": onboarding.baseline_gate,
}
RECORDS = {
    "build": "build*.json",
    "unit_tests": "unit*.json",
    "component_tests": "component*.json",
    "dependency_security": "dependency-security*.json",
    "system_tests": "system-tests*.json",
}
RERUN = {"build", "unit_tests", "component_tests", "dependency_security"}
ON_COMMAND = {
    "pr_ci": "gh pr checks <n> --repo <upstream_repo>",
}
REPORT_NAMES = ("jacoco.xml", "lcov.info", "coverage.xml")


class Repo:
    def __init__(self, manifest_path: str, doc: dict, entry: dict):
        self.manifest, self.doc, self.entry = manifest_path, doc, entry
        self.task_dir = Path(manifest_path).parent
        self.name = entry.get("name", "")
        self.path = entry.get("path") or next((w.get("path") for w in (doc.get("workspace") or {}).get("worktrees") or []
                                               if w.get("purpose") == "task" and not w.get("removed_at")), "")
        own = entry.get("baseline_commit") or entry.get("base_commit") or entry.get("base_ref") or ""
        shared = (doc.get("scope") or {}).get("base_commit") or ""
        # B236: the task's base_commit is the primary repository's; a dependency repository (mosip-config beside
        # admin-services) diffs against its own base, never the other checkout's commit
        self.base = (own or shared) if entry.get("role") not in (None, "primary") else (shared or own)


def _test_integrity(r: Repo) -> Result:
    approvals = r.task_dir / "approvals.yaml"
    return test_integrity.run(r.path, r.base, str(approvals) if approvals.is_file() else None,
                              r.doc.get("task_type") in systest.BEHAVIOUR_PRESERVING, r.manifest)


def _coding_standards(r: Repo) -> Result:
    records = sorted(str(p) for p in (r.task_dir / "evidence").glob("coding-standards*.json"))
    return coding_standards.run(r.path, r.base, r.manifest, records)


def _secrets(r: Repo) -> Result:
    """Score only the lines this change added (a moved file is diffed against its source); a new file is all added.

    When the diff cannot be read, score every tracked file. An empty list would hide a secret.
    """
    root = Path(r.path)
    try:
        mode, changed, why = changed_or_wide(r.path, r.base)
    except (RuntimeError, OSError) as exc:
        return Result.not_run("secrets", f"changed files could not be listed: {exc}")
    if mode == "wide":
        res = secrets_scan.run(list(changed), r.path, allowlist=_secrets_allow(r), lines=None)
        res.add("SLC-002", INFO, f"changed files could not be read ({why}); scanned tracked and untracked files")
        return res.finish()
    renames = rename_sources(root, r.base)
    files, lines = [], {}
    for f, st in changed.items():
        if st == "D":
            continue
        files.append(f)
        added = {n for n, _ in coding_standards._added_lines(root, r.base, f, renames.get(f))}
        if not added and st == "A":
            continue                       # untracked: not in git diff, so every line is new
        lines[f] = added
    return secrets_scan.run(files, r.path, allowlist=_secrets_allow(r), lines=lines)


def _secrets_allow(r: Repo) -> str | None:
    allow = r.task_dir / "evidence" / "secrets-allow.txt"
    return str(allow) if allow.is_file() else None


def _reports_under(root: Path) -> list[Path]:
    if not root.exists():
        return []
    if root.is_file():
        return [root] if root.name in REPORT_NAMES else []
    return [p for name in REPORT_NAMES for p in root.rglob(name)]


def _coverage_report(r: Repo) -> str:
    """JaCoCo, lcov or coverage.xml next to the unit run: its cwd, a copied report, or the evidence folder."""
    roots: list[Path] = []
    folder = r.task_dir / "evidence"
    if folder.is_dir():
        roots.append(folder)
        for path in sorted(folder.glob("*.json")):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(rec, dict) or not _record_matches("unit_tests", path, rec):
                continue
            if rec.get("cwd"):
                roots.append(Path(rec["cwd"]))
            for key in ("report",):
                if rec.get(key):
                    roots.append(Path(rec[key]))
            for one in rec.get("reports") or []:
                roots.append(Path(one))
    found = [p for root in roots for p in _reports_under(root)]
    if not found:
        return ""
    return str(max(found, key=lambda p: p.stat().st_mtime))


def _diff_coverage(r: Repo) -> Result:
    from . import diff_coverage
    report = _coverage_report(r)
    if not report:
        return Result.not_run("diff-coverage", "no jacoco.xml, lcov.info or coverage.xml beside the unit run "
                               "(adlc run --kind unit, then jacoco:report or --cov-report)")
    return diff_coverage.run(r.path, r.base, report)


def _regression_pair(r: Repo) -> tuple[str, str] | None:
    folder = r.task_dir / "evidence"
    if not folder.is_dir():
        return None
    pair = None
    for path in sorted(folder.glob("full-regression*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        inputs = (rec.get("inputs") or {}) if isinstance(rec, dict) else {}
        base, cand = inputs.get("baseline") or "", inputs.get("candidate") or ""
        if base and cand and Path(base).exists() and Path(cand).exists():
            pair = (str(base), str(cand))
    return pair


def _full_regression(r: Repo) -> Result:
    from . import regression, regression_decision
    pair = _regression_pair(r)
    if not pair:
        return Result.not_run("full-regression", "no evidence/full-regression*.json naming a baseline and a candidate "
                               "that still exist (adlc regression --out <task>/evidence/full-regression.json)")
    return regression.run(pair[0], pair[1], regression_decision.deferred_tests(r.doc) or None)


def _open_exception(doc: dict, gate: str) -> bool:
    from .exceptions import live
    return any(e.get("gate") == gate and not e.get("removed_at") and not e.get("test_ids") and not manifest.foreign(e)
               and e.get("approver") and e.get("reason") and e.get("timestamp") and live(e, doc)
               for e in doc.get("exceptions") or [])


def _exception_follow_up(doc: dict, gate: str) -> str:
    keys = [str(e.get("follow_up")) for e in doc.get("exceptions") or []
            if e.get("gate") == gate and not e.get("removed_at") and e.get("follow_up") and not manifest.foreign(e)]
    return ", ".join(dict.fromkeys(keys))


def _branch_scope(r: Repo) -> Result:
    remote, target = r.entry.get("upstream_remote") or "upstream", r.entry.get("base_branch")
    if not target:
        return Result.not_run("branch-scope", "scope.repositories[].base_branch is not recorded; record it once with "
                              f"`adlc branch --manifest <task-manifest.json> --repo {r.path} --upstream "
                              f"{remote}/<base branch>` (the branch the PR targets)")
    return branch.run(r.path, f"{remote}/{target}", r.base, branch.manifest_keys(r.manifest),
                      list(r.entry.get("allow_commits") or []) + branch.approved_commits(r.manifest),
                      prefix=branch.prefix_required(r.manifest))


def _upstream(r: Repo) -> str:
    branch_name = r.entry.get("base_branch") or ""
    return f"{r.entry.get('upstream_remote') or 'upstream'}/{branch_name}" if branch_name else ""


REPO_RUNNERS = {
    "coding_standards": _coding_standards,
    "robustness": lambda r: robustness.run(r.path, r.base, r.manifest),
    "requirement_fit": lambda r: requirement_fit.run(r.path, r.base, r.manifest),
    "change_scope": lambda r: change_scope.run(r.path, r.base, r.manifest),
    "test_integrity": _test_integrity,
    "migration_pairing": lambda r: migration.run(r.path, r.base),
    "secrets": _secrets,
    "dco": lambda r: dco.for_repo(r.path, r.base, _upstream(r)),
    "branch_scope": _branch_scope,
    "diff_coverage": lambda r: _diff_coverage(r),
    "full_regression": lambda r: _full_regression(r),
}
PER_REPO = {"dco", "branch_scope"}                # gate names MAN-007 expects per repository: `dco:<name>`


KIND_FOR = {
    "build": "build", "unit_tests": "unit", "component_tests": "component",
    "dependency_security": "dependency-security", "system_tests": "system",
}


def _record_matches(gate: str, path: Path, rec: dict) -> bool:
    """A baseline record is not this task's result. `kind` names the gate when the file name does not."""
    if rec.get("role") == "baseline" or ("-base" in path.stem or "baseline" in path.stem) and rec.get("role") != "candidate":
        return False
    return rec.get("kind") == KIND_FOR[gate] or path.match(RECORDS[gate])


def _records(gate: str, r: Repo, rerun: bool) -> Result:
    from . import comment_only
    if gate in comment_only.LANE_GATES and comment_only.applies(getattr(r, "doc", None) or {}):
        res = Result(gate, inputs={"lane": "comment-only"})        # I185: nothing a build or a test reads changed
        res.add("CMT-001", INFO, f"{gate}: every changed file is comments only against the base (adlc comment-only)")
        return res.finish()
    folder = r.task_dir / "evidence"
    found = []
    for path in sorted(folder.glob("*.json")):
        if not path.is_file() or path.name.endswith(".rerun.json"):
            continue
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = {}
        if _record_matches(gate, path, rec if isinstance(rec, dict) else {}):
            found.append(path)
    if not found:
        return Result.not_run(gate, f"no {folder.name}/{RECORDS[gate]}: record it with adlc run --repo {r.path} --out "
                                    f"<task>/evidence/{RECORDS[gate].replace('*', '')} -- <command>")
    found, superseded = _newest_per_repo(found) if gate in RERUN else (found, [])
    res = Result(gate, inputs={"records": [str(p) for p in found]})
    for old, new in superseded:
        res.add("EVD-022", INFO, f"{old.name} superseded by the newer {new.name}", path=str(old))
    for p in found:
        one = _rerun(p, r) if rerun and gate in RERUN else None
        if one is None or one.status == "PASS":
            one = evidence.run(str(p), r.path)
        res.findings += one.findings
        if gate in ("unit_tests", "component_tests"):
            try:
                cmd = str((json.loads(p.read_text(encoding="utf-8")) or {}).get("command") or "")
            except (OSError, ValueError, AttributeError):
                cmd = ""
            ignored = evidence.ignores_tests(cmd)
            if ignored:
                res.add("EVD-021", BLOCK, f"{p.name} ran with `{ignored}`: failing tests exit 0, so it proves nothing",
                        path=str(p), remediation="re-record the run without it")
        if gate == "unit_tests":
            _below_baseline(folder, p, res)
        if one.status == "NOT_RUN":
            res.status = "NOT_RUN"
            res.summary = one.summary
    return res.finish()


def _ran(path: Path, rec: dict) -> int | None:
    # the Maven log's module summaries first: the kept reports can miss a module (PMS-INTO-ADMIN baseline: log 3308,
    # reports 2864), and both sides of the comparison must be counted the same way
    log = Path(rec.get("log") or path.with_suffix(".log"))
    total = evidence.case_counts(log, None).get("total")
    kept = path.resolve().parent / "reports" / path.stem
    if total is None and kept.is_dir():
        total = evidence.case_counts(log, str(kept)).get("total")
    if total is None:
        total = (rec.get("cases") or {}).get("total") if isinstance(rec.get("cases"), dict) else None
    return total


def _below_baseline(folder: Path, record: Path, res: Result) -> None:
    """B168: the unit gate is the whole suite. PMS-INTO-ADMIN recorded targeted runs as unit-b11/b12.json (35 and 47
    tests, exit 0) against a 3,308-test baseline; a passing targeted record, if newest, satisfied unit_tests."""
    base_path = folder / "baseline-unit.json"
    try:
        base = json.loads(base_path.read_text(encoding="utf-8"))
        rec = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(base, dict) or not isinstance(rec, dict):
        return
    same_repo = lambda x: str(Path(x).resolve()).lower() if x else ""      # noqa: E731
    if base.get("repo") and rec.get("repo") and same_repo(base["repo"]) != same_repo(rec["repo"]):
        return
    want, got = _ran(base_path, base), _ran(record, rec)
    if not want or got is None or got >= want:
        return
    res.add("EVD-023", BLOCK, f"{record.name} ran {got} tests, fewer than the {want} of baseline-unit.json: the unit gate "
                              "needs the whole suite, not a targeted run", path=str(record),
            remediation=f"re-record the full suite with the baseline's command ({str(base.get('command') or '')[:160]}); "
                        "keep a targeted run out of the gate by naming it targeted-<batch>.json without --kind unit")


def _newest_per_repo(paths: list[Path]) -> tuple[list[Path], list[tuple[Path, Path]]]:
    """B119: the newest record per repository decides a re-runnable gate (build, unit, component, dependency scan).

    On MOSIP-45835 a clean `unit-final.json` (exit 0, current sources) could not pass unit_tests because the failed
    `unit.json` and a stale `step6-unit-clean.json` from before later edits were still in the evidence folder. Those are
    earlier attempts, not separate results; they are listed as superseded (EVD-022)."""
    from datetime import datetime, timezone
    rows = []
    for p in paths:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = {}
        rec = rec if isinstance(rec, dict) else {}
        repo = str(Path(rec.get("repo") or "").resolve()).lower() if rec.get("repo") else ""
        when = str(rec.get("started_at") or "") or datetime.fromtimestamp(
            p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append((repo, when, p))
    newest: dict[str, tuple[str, Path]] = {}
    for repo, when, p in rows:
        if repo not in newest or when > newest[repo][0]:
            newest[repo] = (when, p)
    keep = {p for _, p in newest.values()}
    superseded = [(p, newest[repo][1]) for repo, _, p in rows if p not in keep]
    return [p for p in paths if p in keep], superseded


def _rerun(record: Path, r: Repo) -> Result:
    return evidence.rerun(str(record), r.path)


def _deterministic(results: dict[str, Result], r: Repo) -> Result:
    """The composite: secrets, plus the TestRig checks for a module with api-test/ (they need its profile and commons)."""
    res = Result("deterministic_validation", inputs={"repo": r.path})
    if (Path(r.path) / "api-test").is_dir():
        return Result.not_run("deterministic_validation", "module has api-test/: run adlc testcase, expected-diff and "
                                                          "coverage (quality-gates.yaml), they need its profile and commons")
    for gate, one in results.items():
        if gate in ("secrets", "test_integrity", "coding_standards", "robustness", "requirement_fit", "migration_pairing"):
            res.findings += [f for f in one.findings if f.severity == BLOCK]
            if one.status == "NOT_RUN":
                res.status = "NOT_RUN"
                res.summary = f"{gate}: {one.summary}"
    return res.finish()


def _select(ctx: manifest.Ctx, state: str | None, every: bool) -> list[str]:
    spec = yaml.safe_load(manifest.GATES.read_text(encoding="utf-8"))["gates"]
    recorded = {g.get("gate") for g in ctx.doc.get("gates", [])}
    needed = recorded | set(ctx.tpl.get("required_gates", []))
    if state == "COMMIT_PR":                       # leaving it needs these on every template, which lists neither
        needed |= set(PUSH)
    out = []
    for name, g in spec.items():
        if name in ctx.tpl.get("not_applicable_gates", {}) and name not in ctx.tpl.get("required_gates", []):
            continue
        required = set(ctx.tpl.get("required_gates") or [])
        if name not in needed or (g.get("state") not in ctx.path and name not in required):
            continue
        if every or g.get("state") == state:
            out.append(name)
    return out


def _worst(results: list[Result]) -> Result:
    for status in ("NOT_RUN", "FAIL"):
        for one in results:
            if one.status == status:
                return one
    return results[0]


def _call(name: str, fn) -> Result:
    try:
        return fn()
    except Exception as e:                 # a validator that crashes must never read as PASS
        return Result.not_run(name, f"{type(e).__name__}: {e}")


def _compute(name: str, repos: list[Repo], runnable: list[Repo], rerun: bool, manifest_path: str,
             ran: dict[str, Result] | None = None) -> list[tuple[Repo | None, Result]]:
    """Run one gate. Read-only gates may run together. A rerun of a recorded command stays on the caller."""
    if name in REPO_LESS:
        return [(None, _call(name, lambda: REPO_LESS[name](manifest_path)))]
    per_repo: list[tuple[Repo | None, Result]] = []
    for r in repos:
        if r not in runnable:
            per_repo.append((r, Result.not_run(name, "no repository path or base on the manifest")))
        elif name in RECORDS:
            per_repo.append((r, _call(name, lambda repo=r: _records(name, repo, rerun))))
        elif name == "deterministic_validation":
            per_repo.append((r, _deterministic(ran or {}, r)))
        else:
            per_repo.append((r, _safe(REPO_RUNNERS[name], r, name)))
    return per_repo


def _parallel(names: list[str], repos: list[Repo], runnable: list[Repo], manifest_path: str) -> dict[str, list]:
    """Read-only gates share no result. Four at a time keeps git readable on one checkout."""
    if len(names) <= 1:
        return {name: _compute(name, repos, runnable, False, manifest_path) for name in names}
    out: dict[str, list] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(names))) as pool:
        jobs = {pool.submit(_compute, name, repos, runnable, False, manifest_path): name for name in names}
        for job in jobs:
            out[jobs[job]] = job.result()
    return out


# manifest fields a gate result does not depend on; every other field is an input, so an unknown one re-checks
NOT_INPUTS = {"gates", "current_state", "resume_state", "state_history", "usage", "usage_marks", "usage_ref",
              "approval_requests", "pr", "evidence_refs", "final_report_ref", "finished_at", "version_ack",
              "knowledge_delta", "knowledge_delta_reviewed"}
# task files that change without changing what a gate reads (the manifest itself is hashed field by field)
NOT_INPUT_FILES = ("task-manifest.json", ".guard-post-seen", "usage", "HANDOVER", "HANDOFF")


def _stat_lines(folder: Path, skip=lambda rel: False) -> list[str]:
    rows = []
    for p in folder.rglob("*"):
        rel = p.relative_to(folder).as_posix()
        if skip(rel) or not p.is_file():
            continue
        st = p.stat()
        rows.append(f"{rel}|{st.st_size}|{st.st_mtime_ns}")
    return sorted(rows)


def _fingerprint(manifest_path: str, doc: dict, repos: list[Repo]) -> str:
    """Hash of everything a repository or record gate reads: each checkout's HEAD, uncommitted content and upstream tip,
    the task's files, the manifest's input fields, the module's .adlc folder and this ADLC's own code. The date is part
    of it because an approval or exception can expire. Empty when any part cannot be read: then every gate runs."""
    import hashlib
    import os
    from .gitio import worktree_digest
    from .workspace import CORE
    try:
        parts = [version_current(), datetime.now(timezone.utc).strftime("%Y-%m-%d"), os.environ.get("ADLC_PACK", ""),
                 json.dumps({k: v for k, v in doc.items() if k not in NOT_INPUTS}, sort_keys=True)]
        for folder in (Path(__file__).parent, Path(CORE) / "core"):
            parts += _stat_lines(folder, lambda rel: "__pycache__" in rel)
        task = Path(manifest_path).parent
        parts += _stat_lines(task, lambda rel: rel.startswith("evidence/gates/")
                             or rel.rsplit("/", 1)[-1].startswith(NOT_INPUT_FILES))
        for r in repos:
            parts += [r.name, str(r.path), r.base, head(r.path), worktree_digest(r.path)]
            upstream = _upstream(r)
            if upstream:
                parts.append(_git_out(r.path, "rev-parse", upstream)[1])
            if (Path(r.path) / ".adlc").is_dir():
                parts += _stat_lines(Path(r.path) / ".adlc")
    except (OSError, RuntimeError, ValueError):
        return ""
    return hashlib.sha256("\n".join(parts).encode("utf-8", "surrogatepass")).hexdigest()


def _already_passed(name: str, recorded: dict, repos: list[Repo], mark: str) -> bool:
    """True when every stamp of this gate is a PASS an earlier refresh recorded on these same inputs."""
    if not mark or name in REPO_LESS:              # those read files outside the fingerprint (transcripts, CI files)
        return False
    keys = [name] + ([f"{name}:{r.name}" for r in repos] if name in PER_REPO and len(repos) > 1 else [])
    rows = [recorded.get(k) or {} for k in keys]
    return all(g.get("status") == "PASS" and g.get("inputs_fingerprint") == mark
               and g.get("entry_hash") == manifest.gate_digest(g) for g in rows)


def refresh(manifest_path: str, state: str | None = None, every: bool = False, rerun: bool = False,
            force: bool = False) -> Result:
    res = Result("gates-refresh", inputs={"manifest": manifest_path})
    doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    ctx = manifest.Ctx(doc)
    cur = doc.get("current_state")
    state = state or (doc.get("resume_state") if cur in ("WAITING_FOR_USER", "S_ESCALATE") else cur)
    names = _select(ctx, state, every)
    res.inputs.update(state=state, gates=names)
    repos = [Repo(manifest_path, doc, e) for e in manifest.changed_repos(doc)]
    if not repos:                                  # no entry yet: the worktree recorded on the task is the repository
        repos = [Repo(manifest_path, doc, {})]
    runnable = [r for r in repos if r.path and r.base and Path(r.path).is_dir()]
    if len(runnable) < len(repos) and any(n in REPO_RUNNERS or n in RECORDS or n == "deterministic_validation" for n in names):
        missing = [r for r in repos if not (r.path and r.base and Path(r.path).is_dir())]
        why = "; ".join(f"{getattr(r, 'name', '') or r.path or '?'}: "
                        + ("no base commit" if r.path and Path(r.path).is_dir() else f"no checkout at {r.path or '(no path)'}")
                        for r in missing)
        # I62: name the command; MOSIP-45835 had a path but no base, and nothing said how to record one
        res.add("GAT-004", BLOCK, "scope.repositories[] needs path and baseline_commit (or base_ref) of an existing checkout; "
                                  f"repository gates are recorded NOT_RUN ({why})",
                remediation="; ".join(
                    f"adlc paths base --id {doc.get('task_id') or '<id>'} "
                    + (f"--repo {r.name} " if r.name and len(repos) > 1 else "")
                    + f"--commit <the commit {r.name or 'the task'} branched from>" for r in missing))

    recorded = {g.get("gate"): g for g in doc.get("gates", [])}
    keys = (lambda d: [k for k in [(d.get("tracker") or {}).get("key")]
                       + list((d.get("requirements") or {}).get("story_keys") or []) if k])(doc)
    fresh: dict[str, tuple[str, str, list[str], str]] = {}
    ran: dict[str, Result] = {}
    out_dir = Path(manifest_path).parent / "evidence" / "gates"
    order = sorted(names, key=lambda n: n == "deterministic_validation")
    mark = _fingerprint(manifest_path, doc, runnable) if runnable and len(runnable) == len(repos) else ""
    kept_pass: list[str] = []
    serial: list[str] = []
    together: list[str] = []
    for name in order:
        if (recorded.get(name) or {}).get("status") == "NOT_APPLICABLE":
            res.add("GAT-003", INFO, f"{name}: stays NOT_APPLICABLE ({(recorded[name].get('rationale') or 'no rationale')[:80]})")
            continue
        if name == "full_regression" and _open_exception(doc, name):
            res.add("GAT-003", INFO, f"{name}: stays waived (open exception); refresh does not overwrite it")
            continue
        if name == "deterministic_validation":
            continue
        if name not in REPO_LESS and name not in REPO_RUNNERS and name not in RECORDS:
            spec = ON_COMMAND.get(name) or _who(name)
            res.add("GAT-003", INFO, f"{name}: not refreshed; {spec}")
            continue
        if not (rerun or force) and _already_passed(name, recorded, repos, mark):
            kept_pass.append(name)
            continue
        if rerun and name in RERUN:
            serial.append(name)
        else:
            together.append(name)
    if kept_pass:
        res.add("GAT-007", INFO, f"PASS kept, same commit, inputs and ADLC as when it was recorded: {', '.join(kept_pass)} "
                                 "(--force re-checks them)")
    computed: dict[str, list[tuple[Repo | None, Result]]] = {}
    for name in serial:
        computed[name] = _compute(name, repos, runnable, True, manifest_path)
    computed.update(_parallel(together, repos, runnable, manifest_path))
    if "deterministic_validation" in order and "deterministic_validation" not in computed:
        if (recorded.get("deterministic_validation") or {}).get("status") != "NOT_APPLICABLE":
            for name in together + serial:
                if name in computed:
                    ran[name] = _worst([one for _, one in computed[name]])
            computed["deterministic_validation"] = _compute(
                "deterministic_validation", repos, runnable, False, manifest_path, ran)
    for name in order:
        per_repo = computed.get(name)
        if not per_repo:
            continue
        ran[name] = _worst([one for _, one in per_repo])
        split = name in PER_REPO and len(repos) > 1
        # the COMMIT_PR guard reads the plain name, MAN-007 the per-repository ones
        groups = ([(f"{name}:{r.name}", [(r, one)]) for r, one in per_repo] if split else []) + [(name, per_repo)]
        for gate, items in groups:
            one = _worst([o for _, o in items])
            kept = recorded.get(gate) or {}
            if one.status != "PASS" and kept.get("status") == "PASS" and name not in REPO_LESS:
                other = next((w for w in (_not_this_task(r, ctx, cur, keys, kept.get("checked_at_commit") or "")
                                          for r, _ in items if r) if w), "")
                if other:
                    res.add("GAT-006", WARN, f"{gate}: kept the PASS recorded at {(kept.get('checked_at_commit') or '?')[:10]}; "
                                             f"this refresh read {other}, so its {one.status} is not this task's result",
                            remediation="refresh from the task's own worktree or with the checkout at the task's commit")
                    continue
            if _delegated_pass_still_current(name, one, kept, items):
                res.add("GAT-001", INFO, f"{gate}: PASS kept; api-test/ is decided by testcase, expected-diff and coverage. "
                                         "checker_version renewed")
                commit = _head(items[0][0]) if items and items[0][0] else str(kept.get("checked_at_commit") or "")
                refs = kept.get("evidence_refs") if isinstance(kept.get("evidence_refs"), list) else []
                fresh[gate] = ("PASS", str(kept.get("rationale") or one.summary), refs, commit)
                continue
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{gate.replace(':', '-')}.json"
            out.write_text(one.to_json() + "\n", encoding="utf-8")
            blocks = sorted({f.rule_id for _, o in items for f in o.findings if f.severity == BLOCK and not f.approved_by})
            why = f"{one.summary}" + (f" ({', '.join(blocks)})" if blocks else "") + " [adlc gates refresh]"
            commit = _head(items[0][0]) if items[0][0] else _head(runnable[0] if runnable else None)
            fresh[gate] = (one.status, why, [out.relative_to(Path(manifest_path).parent).as_posix()], commit)
            if one.status != "PASS" and _open_exception(doc, name):
                follow = _exception_follow_up(doc, name)
                res.add("GAT-005", INFO, f"{gate}: EXCEPTED ({one.status}: {why})" + (f"; follow-up {follow}" if follow else ""))
            elif one.status != "PASS":
                res.add("GAT-002", BLOCK, f"{gate}: {one.status}: {why}" + _first_blocks(items),
                        remediation=_block_fix(items, out.relative_to(Path(manifest_path).parent).as_posix()))
            else:
                res.add("GAT-001", INFO, f"{gate}: PASS")
    _record(manifest_path, fresh, mark)
    if not names:
        res.add("GAT-003", INFO, f"no gate belongs to {state} on this template; --all refreshes every gate a command decides")
    return res.finish()


def _git_out(path: str, *args: str) -> tuple[int, str]:
    import subprocess
    p = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout.strip()


def _not_this_task(r: Repo, ctx: manifest.Ctx, cur: str, keys: list[str], at: str) -> str:
    """B143: `gates refresh --all` on T3 (PR_CLOSEOUT, committed) and MOSIP-45850 (COMMIT_PR) read the shared checkout
    holding T2's work and overwrote their PASS records with 587 change_scope BLOCKs. Says what in the checkout is not
    this task's: uncommitted files once the task is past COMMIT_PR, or commits after the recorded PASS that carry
    none of the task's keys. Empty when the checkout is the task's, so a real regression is still recorded."""
    if not (r.path and Path(r.path).is_dir()):
        return ""
    if ctx.idx(cur) > ctx.idx("COMMIT_PR") >= 0:
        _, dirty = _git_out(r.path, "status", "--porcelain", "--untracked-files=no")
        if dirty:
            return f"{len(dirty.splitlines())} uncommitted file(s) in {r.path} after the task was committed"
    if at:
        code, _ = _git_out(r.path, "merge-base", "--is-ancestor", at, "HEAD")
        if code != 0:
            return f"a checkout whose HEAD is not on the recorded commit {at[:10]}"
        _, log = _git_out(r.path, "log", "--format=%h %s", f"{at}..HEAD")
        pats = [branch.key_pattern(k) for k in keys]
        foreign = [line for line in log.splitlines() if line and not any(p.search(line) for p in pats)]
        if foreign and pats:
            return f"{len(foreign)} commit(s) after it from other work ({foreign[0][:60]})"
    return ""


def _open_blocks(items) -> list:
    return [f for _, o in items for f in o.findings if f.severity == BLOCK and not f.approved_by]


def _first_blocks(items, limit: int = 3) -> str:
    """B135: name what blocks. MOSIP-45835 re-ran the 80 s `gates refresh --all` twice to learn that `test_integrity`
    meant TIN-009 on two accepted tests and TIN-003 on one assertion."""
    rows = _open_blocks(items)
    if not rows:
        return ""
    shown = []
    for f in rows[:limit]:
        where = f" {f.path}" if f.path and f.path not in str(f.message) else ""
        shown.append(f"{f.rule_id}{where}: {' '.join(str(f.message).split())[:160]}")
    more = f"; +{len(rows) - limit} more" if len(rows) > limit else ""
    return "\n           - " + "\n           - ".join(shown) + more


def _block_fix(items, record: str) -> str:
    fixes = []
    for f in _open_blocks(items):
        fix = (getattr(f, "remediation", None) or "").strip()
        if fix and fix not in fixes:
            fixes.append(fix)
    head = "; ".join(fixes[:2]) if fixes else "fix it"
    return f"{head}; or a human records an exception (full findings: {record})"


def _safe(runner, r: Repo, name: str) -> Result:
    try:
        return runner(r)
    except Exception as e:                 # a validator that crashes must never read as PASS
        return Result.not_run(name, f"{type(e).__name__}: {e}")


def _delegated_pass_still_current(name: str, one: Result, kept: dict, items) -> bool:
    """A module with api-test/ cannot recompute deterministic_validation here. Keep a PASS whose commit is still HEAD."""
    if name != "deterministic_validation" or one.status != "NOT_RUN" or kept.get("status") != "PASS":
        return False
    if not any(r and r.path and (Path(r.path) / "api-test").is_dir() for r, _ in items):
        return False
    commits = kept.get("checked_at_commits") if isinstance(kept.get("checked_at_commits"), dict) else {}
    checked = str(kept.get("checked_at_commit") or "")
    seen = False
    for r, _ in items:
        if not r or not r.path:
            continue
        sha = _head(r)
        if not sha:
            return False
        seen = True
        want = str(commits.get(r.name) or checked)
        if not want or want != sha:
            return False
    return seen


def _head(r: Repo | None) -> str:
    try:
        return head(r.path) if r and r.path else ""
    except RuntimeError:
        return ""


def _who(name: str) -> str:
    g = yaml.safe_load(manifest.GATES.read_text(encoding="utf-8"))["gates"].get(name) or {}
    if g.get("agent"):
        return f"its result comes from {g['agent']}"
    if g.get("commands"):
        # I79: repo_ready is stamped by `adlc branch`; "no single command" sent the orchestrator to the yaml
        cmds = [c if str(c).startswith("adlc ") else f"adlc {c}" for c in g["commands"]]
        return "its result comes from `" + "` / `".join(str(c) for c in cmds) + "`"
    return f"no single command here decides it ({g.get('enforced_by') or 'a person'}); see core/quality-gates.yaml"


def _record(manifest_path: str, fresh: dict, mark: str = "") -> None:
    if not fresh:
        return
    p = Path(manifest_path)
    doc = json.loads(p.read_text(encoding="utf-8"))             # re-read: a validator may have written to the task
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    gates = doc.setdefault("gates", [])
    for gate, (status, why, refs, commit) in fresh.items():
        entry = next((g for g in gates if g.get("gate") == gate), None)
        if entry is None:
            entry = {"gate": gate}
            gates.append(entry)
        if gate in BOUND or tree_name(gate):
            if not commit:
                commit = branch_head(doc)
        if tree_name(gate) and ":" not in gate:
            heads = [(name, sha) for name, sha in checkout_heads(doc) if sha]
            if len(heads) > 1:
                entry["checked_at_commits"] = {name: sha for name, sha in heads}
        if gate in BOUND:
            entry["inputs_hash"] = digest(doc, gate)
        entry.update(status=status, rationale=why, evidence_refs=refs, checked_at_commit=commit, checked_at=at,
                     recorded_by="command", checker_version=version_current())
        entry.pop("inputs_fingerprint", None)
        if mark and status == "PASS":
            entry["inputs_fingerprint"] = mark
        entry.pop("entry_hash", None)
        entry.pop("checker_seal", None)
        entry["entry_hash"] = manifest.gate_digest(entry)
        entry["checker_seal"] = manifest.checker_seal(entry)
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest.stamp_manifest(manifest_path)
