"""Thin task queue over tasks/*/task-manifest.json. Not a daemon. `start` is a conductor only.

  python -m adlc task list
  python -m adlc task status --id <id>
  python -m adlc task resume --id <id>
  python -m adlc task new --type feature --id <id>
  python -m adlc task start --id <id> [--type feature]   # conductor: next --to, not the crew
  python -m adlc start --id <id> [--type feature]        # same
  python -m adlc task export --id <id> --out <dir-or-zip>
  python -m adlc task import --from <dir-or-zip> [--id <id>]

  TSK-001  unknown task id                                                                          BLOCK
  TSK-002  new: id exists, invalid, or unknown type                                                 BLOCK
  TSK-003  resume: WAITING_FOR_USER / S_ESCALATE without resume_state                               BLOCK
  TSK-004  INFO listing / next-step (never walks the crew)                                          INFO
  TSK-005  export/import: missing id, dest, or archive                                              BLOCK
  TSK-006  export/import done (manifest + packets + evidence JSON; logs stay behind)                INFO
  TSK-007  start (conductor): next --to and whether that transition would pass; never applies       INFO
  TSK-008  activate / deactivate: pin the active task in .adlc-work/active-task
  TSK-009  adlc resume: hand-over generated from the manifest (handover.py)
  TSK-010  worktree: create the task worktree and enable the plugin in it; context is found, not copied (ADR-0009)
  TSK-011  new: a --repo is not a git checkout, or no clone at all (the task would land in the plugin cache)   BLOCK
  TSK-012  close: record final_report_ref (--report), remove clean task worktrees, apply FINAL_REPORT -> DONE
  TSK-013  activate: another open task shares this checkout and has uncommitted changes in its scope         BLOCK
  TSK-014  status: this linked worktree enables no ADLC plugin, so no ADLC hook runs in it (B237)           WARN
  TSK-015  another open task shares this task's ticket or base and its paths (I194)                      WARN
           (a dirty path that task's approved_paths or scope_change grants cover and this task's do not;
           a task with no approved_paths covers every path)

Workspace: ADLC_TASKS=<dir>, else `new --repo <clone>`, else <clone>/.adlc-work/tasks/ in a repository with .adlc/, else <core>/tasks/
(see workspace.py).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import gitio, manifest, version, workspace
from .result import BLOCK, INFO, WARN, Result

CORE = Path(__file__).resolve().parents[2]
ID_RX = re.compile(r"^[A-Za-z0-9._-]+$")
KNOWN_TYPES = (
    "feature", "bug-fix", "refactor", "dependency-upgrade", "database-migration",
    "incident", "release", "test-automation", "module-onboarding", "documentation",
    "dev-tooling", "bug-fix-fast", "service-consolidation", "review-round",
    "dependency-upgrade-fast",
)


def tasks_root() -> Path:
    return workspace.tasks_root()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def skeleton(task_id: str, task_type: str) -> dict:
    tpl = manifest.load_template(task_type) or {}
    doc = {
        "task_id": task_id,
        "adlc_version": version.current(),
        "task_type": task_type,
        "risk_tier": tpl.get("risk_tier") or "L2",
        "outcome": "IN_PROGRESS",
        "current_state": "INTAKE",
        "initial_state": "INTAKE",
        "started_at": now_iso(),
        "scope": {"module": "", "repositories": [], "approved_paths": []},
        "requirements": {"source_refs": [], "acceptance_criteria": [], "open_ambiguities": 0},
        "testcases": {"canonical_format": "none"},
        "repair": {"attempt_count": 0, "dev_attempt_count": 0, "attempt_history": [], "classification": ""},
        "reviews": {"implementation_review": "NOT_STARTED", "fresh_context_review": "NOT_STARTED"},
        "gates": [],
        "approvals": [],
        "evidence_refs": [],
        "tracker": {},                      # INPUT_VALIDATION: linked, or created on approval (MAN-017)
        "github": {"issue": None, "subtasks": [], "pull_request": None},
    }
    from . import slices
    return slices.attach(doc)


def _load(task_id: str) -> tuple[Path | None, dict | None, str]:
    path = tasks_root() / task_id / "task-manifest.json"
    if not path.is_file():
        return path, None, f"no manifest at {path}"
    try:
        return path, json.loads(path.read_text(encoding="utf-8")), ""
    except (OSError, ValueError) as e:
        return path, None, str(e)


def _iter() -> list[tuple[str, Path, dict]]:
    root = tasks_root()
    if not root.is_dir():
        return []
    found: list[tuple[str, Path, dict]] = []
    for child in sorted(root.iterdir()):
        man = child / "task-manifest.json"
        if not man.is_file():
            continue
        try:
            doc = json.loads(man.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        found.append((child.name, man, doc))
    return found


def _next_state(doc: dict) -> str | None:
    src = doc.get("current_state")
    if src in ("WAITING_FOR_USER", "S_ESCALATE"):
        return doc.get("resume_state")
    ctx = manifest.Ctx(doc)
    nxt = ctx.next_states(src or "")
    forward = [n for n in nxt if ctx.idx(n) > ctx.idx(src or "")]     # a loop-back is not the way on
    return (forward or nxt or [None])[0]


def _budget_note(doc: dict) -> str:
    usage = Path(tasks_root() / doc.get("task_id", "") / "usage.json")
    if usage.is_file():
        try:
            data = json.loads(usage.read_text(encoding="utf-8"))
            overall = data.get("overall") or {}
            budget = data.get("budget") or {}
            cap, metric = budget.get("per_task"), budget.get("metric") or "weighted"
            spent = overall.get("budgeted", overall.get(metric, 0)) or 0
            note = f"tokens {metric} {int(spent):,}/{int(cap):,}" if cap else f"tokens {metric} {int(spent):,}"
            # I61: with a person's token_budget exception in force, the figure that matters is its ceiling, not the
            # default per_task ("14,764,518/4,000,000 (3.7x)" read as an overrun while 26M was approved).
            from . import usage as _usage
            exc = _usage.budget_exception(doc) if cap else None
            limit = _usage.exception_ceiling(exc, cap)[0] if exc else None
            if limit:
                note = f"tokens {metric} {int(spent):,}/{int(limit):,} approved (default {int(cap):,})"
                if spent > limit:
                    note += f" ({spent / limit:.1f}x)"
            elif cap and spent > cap:
                note += f" ({spent / cap:.1f}x)"
            return note
        except (OSError, ValueError, TypeError):
            pass
    return "tokens unmetered (run adlc usage, or Cursor fire-break)"


def _portable_files(folder: Path) -> list[Path]:
    """Manifest, packets, evidence JSON, usage — not logs or HTML reports."""
    keep: list[Path] = []
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() in {".log", ".html"}:
            continue
        keep.append(p)
    return keep


def _export(task_id: str, dest: str, res: Result) -> Result:
    path, doc, err = _load(task_id)
    if doc is None:
        res.add("TSK-001", BLOCK, err)
        return res.finish()
    src = path.parent
    out = Path(dest)
    if out.suffix.lower() == ".zip":
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in _portable_files(src):
                zf.write(f, f.relative_to(src).as_posix())
        res.add("TSK-006", INFO, f"exported {task_id} -> {out} (logs omitted)")
    else:
        dest_dir = out / task_id if out.exists() or out.suffix == "" else out
        dest_dir.mkdir(parents=True, exist_ok=True)
        for f in _portable_files(src):
            target = dest_dir / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
        res.add("TSK-006", INFO, f"exported {task_id} -> {dest_dir} (logs omitted)")
    return res.finish()


def _import(archive: str, task_id: str | None, res: Result) -> Result:
    src = Path(archive)
    if not src.exists():
        res.add("TSK-005", BLOCK, f"no archive at {src}")
        return res.finish()
    dest_id = task_id or (src.stem if src.suffix.lower() == ".zip" else src.name)
    dest = tasks_root() / dest_id
    if dest.exists():
        res.add("TSK-002", BLOCK, f"{dest} already exists")
        return res.finish()
    dest.mkdir(parents=True)
    if src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src) as zf:
            zf.extractall(dest)
    else:
        for f in _portable_files(src):
            target = dest / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
    if not (dest / "task-manifest.json").is_file():
        shutil.rmtree(dest, ignore_errors=True)
        res.add("TSK-005", BLOCK, "archive has no task-manifest.json")
        return res.finish()
    res.add("TSK-006", INFO, f"imported {dest_id} -> {dest}. Resume: python -m adlc task resume --id {dest_id}")
    res.inputs["manifest"] = str(dest / "task-manifest.json")
    return res.finish()


def _enable_plugin(tree: Path, ctx: Path | None, clone: Path | None = None) -> None:
    """Project settings of the worktree enable ADLC Framework the way the module does; the base branch may not (ADR-0009).
    B237: the module's own untracked `.claude/settings.local.json` counts too, and wins. A checkout that enabled
    adlc@adlc-local there (and disabled adlc@mosip-labs) gave its worktree no ADLC hooks at all."""
    wanted: dict = {}
    sources = [ctx.parent / ".claude" / "settings.json"] if ctx else []
    if clone:
        sources += [clone / ".claude" / "settings.json", clone / ".claude" / "settings.local.json"]
    for source in sources:
        if source.is_file() and source.parent.parent != tree:
            try:
                mod = json.loads(source.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for key in ("enabledPlugins", "extraKnownMarketplaces"):
                if isinstance(mod.get(key), dict):
                    wanted[key] = {**wanted.get(key, {}), **mod[key]}
    wanted = wanted or {"enabledPlugins": {"adlc@mosip-labs": True}}
    if _adlc_enabled(tree):
        return                                         # the worktree already turns an adlc plugin on: nothing to add
    local = tree / ".claude" / "settings.local.json"
    try:
        have = json.loads(local.read_text(encoding="utf-8")) if local.is_file() else {}
    except ValueError:
        have = {}
    for key, val in wanted.items():
        have[key] = {**val, **(have.get(key) or {})}   # the user's own settings win
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(json.dumps(have, indent=2) + "\n", encoding="utf-8")


def _adlc_enabled(top: Path) -> bool:
    """An adlc plugin is on in this checkout's project settings (settings.local.json overrides settings.json)."""
    on: dict = {}
    for name in ("settings.json", "settings.local.json"):
        f = top / ".claude" / name
        try:
            on.update(json.loads(f.read_text(encoding="utf-8")).get("enabledPlugins") or {}) if f.is_file() else None
        except (ValueError, AttributeError):
            pass
    return any(k.split("@")[0] == "adlc" and v for k, v in on.items())


def _base_of(doc: dict) -> str:
    repo = next(iter(manifest.changed_repos(doc)), None) or {}
    return str(repo.get("baseline_commit") or (doc.get("scope") or {}).get("base_commit") or "")


def _readable(doc: object) -> bool:
    """Another task's manifest has the shape the overlap check reads. That task's own check reports what is wrong with
    it (MAN-001); here it crashed the plan approval and `adlc status` of the task beside it."""
    if not isinstance(doc, dict):
        return False
    scope, tracker = doc.get("scope") or {}, doc.get("tracker") or {}
    if not isinstance(scope, dict) or not isinstance(tracker, dict):
        return False
    repos, paths = scope.get("repositories", []), scope.get("approved_paths") or []
    return (isinstance(repos, list) and all(isinstance(r, dict) for r in repos)
            and isinstance(paths, list) and all(isinstance(p, str) for p in paths))


def overlapping_tasks(doc: dict, path: str | Path) -> list[str]:
    """I194: other open tasks beside this one that share its ticket or its base commit and whose approved paths
    overlap (or are not set yet on either side). MERGE-PRODUCTION-CONFIG and SPLIT-HOTLIST opened on the same ticket
    and base with opposite aims, and nothing said so. One line per task: id, state, what they share."""
    here = Path(path).resolve()
    key = (doc.get("tracker") or {}).get("key") or ""
    base = _base_of(doc)
    mine = set((doc.get("scope") or {}).get("approved_paths") or [])
    out = []
    for other in sorted(here.parent.parent.glob("*/task-manifest.json")):
        if other.resolve() == here:
            continue
        try:
            o = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not _readable(o):
            continue
        if o.get("current_state") in workspace.TERMINAL_STATES or o.get("outcome") in workspace.TERMINAL_OUTCOMES:
            continue
        okey = (o.get("tracker") or {}).get("key") or ""
        obase = _base_of(o)
        shared = [w for w, same in (("ticket " + key, key and key == okey), ("base " + base[:10], base and base == obase))
                  if same]
        if not shared:
            continue
        theirs = set((o.get("scope") or {}).get("approved_paths") or [])
        common = sorted(p for p in mine for q in theirs if p == q or p.startswith(q.rstrip("/") + "/")
                        or q.startswith(p.rstrip("/") + "/"))
        if mine and theirs and not common:
            continue
        paths = ("paths " + ", ".join(common[:4]) + (" …" if len(common) > 4 else "")) if common else "paths not set yet"
        out.append(f"{o.get('task_id') or other.parent.name} ({o.get('current_state')}): same {' and '.join(shared)}, "
                   f"{paths}")
    return out


def plugin_off(cwd: str | Path) -> str:
    """B237: a reason when `cwd` is a linked worktree whose project settings turn on no adlc plugin, so Claude Code
    runs no ADLC hook there (no guard, no subagent marker); "" otherwise. User settings may still enable it."""
    try:
        top = Path(gitio.git(cwd, "rev-parse", "--show-toplevel").strip())
        gd = Path(gitio.git(top, "rev-parse", "--path-format=absolute", "--git-dir").strip())
        common = Path(gitio.git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    except (RuntimeError, OSError):
        return ""
    if gd.resolve() == common.resolve() or _adlc_enabled(top):
        return ""
    user = Path.home() / ".claude" / "settings.json"
    try:
        mine = json.loads(user.read_text(encoding="utf-8")).get("enabledPlugins") or {} if user.is_file() else {}
    except ValueError:
        mine = {}
    if any(k.split("@")[0] == "adlc" and v for k, v in mine.items()):
        return ""
    main = common.parent
    return (f"no ADLC plugin is enabled in {top.as_posix()}/.claude, so no ADLC hook runs in a session there. "
            f"Copy the enabledPlugins of {main.as_posix()}/.claude/settings.local.json (or settings.json) into "
            f"{top.as_posix()}/.claude/settings.local.json, then restart that session")


def _exclude(clone: Path, patterns: list[str]) -> None:
    """.git/info/exclude is shared by all worktrees: only paths that are never committed, so never `.adlc/`."""
    info = Path(gitio.git(clone, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "info" / "exclude"
    have = info.read_text(encoding="utf-8").splitlines() if info.is_file() else []
    missing = [p for p in patterns if p not in have]
    if missing:
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text("\n".join(have + missing) + "\n", encoding="utf-8")


def _write_doc(path: Path, doc: dict) -> None:
    """Write the manifest and its checksum. `task worktree` and `task close` wrote it without the sidecar, so the next
    check reported the task's own command as a hand edit (MAN-023)."""
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest.stamp_manifest(str(path))


def _in_place(doc: dict) -> bool:
    if (doc.get("workspace") or {}).get("checkout_mode") == "in_place":
        return True
    return any(manifest._approval_live(doc, a, "worktree_exception") for a in doc.get("approvals") or [])


def _worktree(task_id: str | None, base: str | None, branch: str | None, res: Result) -> Result:
    if not task_id:
        res.add("TSK-001", BLOCK, "pass --id")
        return res.finish()
    path, doc, err = _load(task_id)
    if doc is None:
        res.add("TSK-001", BLOCK, err)
        return res.finish()
    wsp = doc.setdefault("workspace", {"checkout_mode": "worktree"})
    clone = Path(wsp.get("clone") or tasks_root().parent.parent)
    if _in_place(doc):
        wsp["checkout_mode"] = "in_place"
        wsp["clone"] = clone.as_posix()
        if base:
            # I118: in place, the task's base and branch were never recorded, so HOTLIST-INTO-ADMIN (stacked on the PMS
            # merge's local commits) had the person run a script that wrote baseline_commit, base_ref and branch.
            if not any(manifest._approval_live(doc, a, "base_branch") for a in doc.get("approvals", [])):
                res.add("TSK-002", BLOCK, "ask the upstream base branch first: no approval base_branch on the task")
                return res.finish()
            try:
                sha = gitio.git(clone, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
                here = gitio.git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip()
            except RuntimeError as e:
                res.add("TSK-002", BLOCK, f"--base {base}: {e}")
                return res.finish()
            if branch and branch != here:
                res.add("TSK-002", BLOCK, f"in place the task works on the checked-out branch {here}, not {branch}")
                return res.finish()
            repo = next(iter(manifest.changed_repos(doc)), None)
            if repo is not None:
                repo.update(path=clone.as_posix(), branch=here, base_ref=base, baseline_commit=sha)
                res.add("TSK-010", INFO, f"base {base} ({sha[:12]}), branch {here}")
        ctx = workspace.context_dir(clone, doc)
        if ctx:
            _enable_plugin(clone, ctx, None)
        _write_doc(path, doc)
        res.add("TSK-010", INFO, f"work in place at {clone.as_posix()}; no worktree is created")
        return res.finish()
    tree = clone / ".adlc-work" / "worktrees" / task_id
    if tree.is_dir() and base:
        _enable_plugin(tree, workspace.context_dir(tree, doc), clone)
        return _rebase_record(path, doc, tree, base, res)
    if not tree.is_dir():
        if not base or not branch:
            res.add("TSK-002", BLOCK, f"{tree} does not exist: pass --base <upstream ref> --branch <name>")
            return res.finish()
        if not any(manifest._approval_live(doc, a, "base_branch") for a in doc.get("approvals", [])):
            res.add("TSK-002", BLOCK, "ask the upstream base branch first: no approval base_branch on the task")
            return res.finish()
        try:
            gitio.git(clone, "worktree", "add", str(tree), "-b", branch, base)
        except RuntimeError as e:
            res.add("TSK-002", BLOCK, f"git worktree add failed: {e}")
            return res.finish()
        wsp.setdefault("worktrees", []).append({"path": tree.as_posix(), "branch": branch, "purpose": "task"})
        wsp["open_worktrees"] = wsp.get("open_worktrees", 0) + 1
        wsp["clone"] = clone.as_posix()
        repo = next(iter(manifest.changed_repos(doc)), None)
        if repo is not None:
            repo.update(path=tree.as_posix(), branch=branch)
            repo.setdefault("baseline_commit", gitio.git(clone, "rev-parse", base).strip())
    _exclude(clone, [".adlc-work/", ".claude/settings.local.json"])
    ctx = workspace.context_dir(tree, doc)
    if ctx and ctx.parent != tree:
        wsp["context_dir"] = ctx.as_posix()
    _enable_plugin(tree, ctx, clone)
    _write_doc(path, doc)
    res.inputs.update(worktree=tree.as_posix(), context=str(ctx or ""))
    for line in overlapping_tasks(doc, path):
        res.add("TSK-015", WARN, f"another open task works on the same thing: {line}. Decide the order with the "
                                 "person before work starts")
    if ctx is None:
        res.add("TSK-010", WARN, "no .adlc/ found in the clone or its worktrees: onboard the module first")
    res.add("TSK-010", INFO, f"open the session in {tree.as_posix()}; it finds task {task_id} and context "
                             f"{ctx.as_posix() if ctx else '(none)'} by itself")
    return res.finish()


def _rebase_record(path: Path, doc: dict, tree: Path, base: str, res: Result) -> Result:
    """B231: record a new base for a task whose worktree branch was moved onto it. REVIEW-ROUND-3's branch was moved
    from b5896dd01b to round 2's pushed d614d90367 while the task kept b5896dd01b, so test_integrity, deterministic
    validation and the never-waivable secrets gate judged round 2's changes as round 3's: three person decisions. The
    new base must be an ancestor of the worktree's HEAD (the branch really sits on it); records made against the old
    base are marked stale by their commit check."""
    if not any(manifest._approval_live(doc, a, "base_branch") for a in doc.get("approvals", [])):
        res.add("TSK-002", BLOCK, "ask the upstream base branch first: no approval base_branch on the task")
        return res.finish()
    try:
        sha = gitio.git(tree, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
        head = gitio.git(tree, "rev-parse", "HEAD").strip()
        gitio.git(tree, "merge-base", "--is-ancestor", sha, head)
    except RuntimeError:
        res.add("TSK-002", BLOCK, f"--base {base} is not an ancestor of the worktree's HEAD: move the branch onto it "
                                  f"first (git -C {tree.as_posix()} rebase {base}, or merge --ff-only)")
        return res.finish()
    repo = next(iter(manifest.changed_repos(doc)), None)
    if repo is None:
        res.add("TSK-002", BLOCK, "the task names no repository to rebase")
        return res.finish()
    old = repo.get("baseline_commit") or ""
    if old == sha:
        res.add("TSK-010", INFO, f"base is already {sha[:12]}")
        return res.finish()
    repo.setdefault("base_history", []).append({"from": old, "to": sha, "ref": base, "at": _now_iso()})
    repo.update(base_ref=base, baseline_commit=sha)
    scope = doc.setdefault("scope", {})
    if scope.get("base_commit"):
        scope["base_commit"] = sha
    _write_doc(path, doc)
    res.add("TSK-010", INFO, f"base {old[:12] or '(none)'} -> {sha[:12]} ({base}); gates and reviews compare with it "
                             "from now on: run `adlc gates refresh` before the next move")
    return res.finish()


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _close(task_id: str | None, report: str | None, res: Result) -> Result:
    """FINAL_REPORT -> DONE without hand edits: record final_report_ref, remove clean task worktrees, apply DONE."""
    if not task_id:
        res.add("TSK-001", BLOCK, "pass --id")
        return res.finish()
    path, doc, err = _load(task_id)
    if doc is None:
        res.add("TSK-001", BLOCK, err)
        return res.finish()
    if report:
        rp = Path(report)
        if not rp.is_file():
            res.add("TSK-012", BLOCK, f"--report {report} does not exist")
            return res.finish()
        try:
            doc["final_report_ref"] = rp.resolve().relative_to(path.parent.resolve()).as_posix()
        except ValueError:
            doc["final_report_ref"] = rp.resolve().as_posix()
    elif not doc.get("final_report_ref"):
        res.add("TSK-012", BLOCK, "no final report recorded: pass --report <task>/final-report.md")
        return res.finish()
    wsp = doc.get("workspace") or {}
    clone = Path(wsp.get("clone") or path.parents[3])
    for w in wsp.get("worktrees") or []:
        tree = Path(w.get("path") or "")
        if w.get("removed_at") or not w.get("path"):
            continue
        if wsp.get("checkout_mode") == "in_place" or (clone.exists() and tree.exists() and tree.resolve() == clone.resolve()):
            res.add("TSK-012", INFO, f"work in place: {tree.as_posix()} is kept")
            continue
        if tree.is_dir():
            dirty = gitio.git(tree, "status", "--porcelain", check=False).strip()
            if dirty:
                res.add("TSK-012", WARN, f"{tree} has uncommitted changes: kept (commit or discard them, then close again)")
                continue
            try:
                gitio.git(clone, "worktree", "remove", str(tree))
            except RuntimeError as e:
                res.add("TSK-012", WARN, f"could not remove {tree}: {e}")
                continue
        w["removed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        res.add("TSK-012", INFO, f"worktree {tree.as_posix()} removed (branch {w.get('branch', '?')} kept)")
    if wsp.get("worktrees") is not None:
        wsp["open_worktrees"] = sum(1 for w in wsp["worktrees"] if not w.get("removed_at"))
    _write_doc(path, doc)
    if doc.get("current_state") == "FINAL_REPORT":
        done = manifest.apply(str(path), "DONE", "adlc task close")
        for f in done.findings:
            if f.severity == BLOCK:
                res.add(f.rule_id, BLOCK, f.message, path=f.path, evidence=f.evidence)
        if done.status == "PASS":
            res.add("TSK-012", INFO, f"{task_id} -> DONE")
    elif doc.get("current_state") != "DONE":
        res.add("TSK-012", WARN, f"{task_id} is at {doc.get('current_state')}: report recorded; DONE follows FINAL_REPORT")
    try:
        if workspace.active_file().read_text(encoding="utf-8").strip() == task_id:
            workspace.active_file().unlink()
    except OSError:
        pass
    return res.finish()


def _repo_paths(doc: dict) -> set[str]:
    return {str(Path(r["path"]).resolve()) for r in (doc.get("scope") or {}).get("repositories") or []
            if r.get("path") and Path(r["path"]).is_dir()}


def _dirty_paths(repo: Path) -> list[str]:
    """Repo-relative paths with uncommitted changes (both sides of a rename), untracked files included."""
    out = []
    for line in gitio.git(repo, "status", "--porcelain", "--untracked-files=all", check=False).splitlines():
        entry = line[3:].strip()
        for part in entry.split(" -> "):
            part = part.strip().strip('"').replace("\\", "/")
            if part:
                out.append(part)
    return out


def _covers(doc: dict, path: str) -> bool | None:
    """Whether the task's plan covers `path`: an approved_paths glob or a recorded scope_change grant.

    None when the task has no approved_paths yet: its scope is unknown, so it is taken to cover every path.
    """
    from .change_scope import _match
    approved = (doc.get("scope") or {}).get("approved_paths") or []
    if not approved:
        return None
    if any(_match(path, p) for p in approved):
        return True
    from .change_scope import scope_grants
    return any(_match(path, g) for _, g in scope_grants(doc))


def _dirty_shared(doc: dict, task_id: str) -> str:
    """Another open task shares this checkout and has uncommitted changes in its own scope.

    A dirty path blocks when the other task covers it and this task does not. Uncommitted work that belongs to this
    task (it covers the path) does not block, even if a committed, still-open task once covered the same file
    (MOSIP-45836 behind MOSIP-45834 and MOSIP-45841, both committed and waiting for push).
    """
    mine = _repo_paths(doc)
    if not mine:
        return ""
    for tid, _path, other in _iter():
        if tid == task_id or other.get("current_state") in workspace.TERMINAL_STATES or other.get("outcome") in workspace.TERMINAL_OUTCOMES:
            continue
        for shared in mine & _repo_paths(other):
            dirty = _dirty_paths(Path(shared))
            if not dirty:
                continue
            theirs = [p for p in dirty if _covers(other, p) is not False and not _covers(doc, p)]
            if theirs:
                shown = ", ".join(theirs[:5]) + (f" (+{len(theirs) - 5} more)" if len(theirs) > 5 else "")
                return f"{shared} has uncommitted changes in {tid}'s scope ({shown}) while {tid} is open"
    return ""


def run(action: str, task_id: str | None = None, task_type: str | None = None,
        out: str | None = None, archive: str | None = None, base: str | None = None, branch: str | None = None,
        repos: list[str] | None = None, report: str | None = None, tracker_url: str | None = None,
        inherit: str | None = None, from_jira: str | None = None, no_ticket: str | None = None) -> Result:
    res = Result("task", inputs={"action": action, "root": str(tasks_root())})
    if action == "close":
        return _close(task_id, report, res)
    if action == "stop":
        if not task_id:
            res.add("TSK-001", BLOCK, "pass --id")
            return res.finish()
        path, doc, err = _load(task_id)
        if doc is None:
            res.add("TSK-001", BLOCK, err)
            return res.finish()
        from .records import cancel_open_requests
        return cancel_open_requests(str(path))
    if action == "list":
        rows = _iter()
        res.inputs["count"] = len(rows)
        if not rows:
            res.add("TSK-004", INFO, f"no tasks under {tasks_root()} — `adlc task new --type feature --id <id>`")
            return res.finish()
        active, why = workspace.active_manifest()
        res.inputs["active"] = active.parent.name if active else ""
        for tid, path, doc in rows:
            here = active is not None and path.resolve() == active.resolve()
            res.add("TSK-004", INFO,
                    f"{'* ' if here else '  '}{tid}: {doc.get('task_type')} {doc.get('current_state')} {doc.get('outcome')} "
                    f"{_budget_note(doc)}" + (f" [active: {why}]" if here else ""), evidence=str(path))
        return res.finish()
    if action == "activate":
        if not task_id:
            res.add("TSK-001", BLOCK, "pass --id")
            return res.finish()
        path, doc, err = _load(task_id)
        if doc is None:
            res.add("TSK-001", BLOCK, err)
            return res.finish()
        if doc.get("current_state") in workspace.TERMINAL_STATES or doc.get("outcome") in workspace.TERMINAL_OUTCOMES:
            res.add("TSK-008", BLOCK, f"{task_id} is closed ({doc.get('current_state')}, {doc.get('outcome')})")
            return res.finish()
        here = workspace.worktree_task()
        if here:                                  # B227: the active-task file belongs to the main checkout's session
            if here == task_id:
                res.add("TSK-008", INFO, f"this worktree already selects {task_id}; the shared active task is unchanged")
                return res.finish()
            res.add("TSK-008", BLOCK, f"this is {here}'s worktree: activating {task_id} here would switch the main "
                                      "checkout's session to it", remediation=f"open the session in {task_id}'s worktree")
            return res.finish()
        shared = _dirty_shared(doc, task_id)
        if shared:
            res.add("TSK-013", BLOCK, shared, remediation="commit the other task's changes through its workflow, or use a separate task worktree")
            return res.finish()
        workspace.active_file().write_text(task_id + "\n", encoding="utf-8")
        res.add("TSK-008", INFO, f"{task_id} is the active task ({workspace.active_file()}); a session inside another "
                                 "task's worktree still follows that worktree")
        return res.finish()
    if action == "deactivate":
        workspace.active_file().unlink(missing_ok=True)
        res.add("TSK-008", INFO, "no task pinned; the rails fall back to the newest open manifest")
        return res.finish()
    if action == "worktree":
        return _worktree(task_id, base, branch, res)
    if action == "new":
        if not task_id or not ID_RX.match(task_id):
            res.add("TSK-002", BLOCK, "pass --id with letters, digits, dot, underscore or hyphen")
            return res.finish()
        if task_type not in KNOWN_TYPES:
            res.add("TSK-002", BLOCK, f"unknown type {task_type!r}: {', '.join(KNOWN_TYPES)}")
            return res.finish()
        clones: list[Path] = []
        for r in repos or []:
            top = gitio.git(Path(r), "rev-parse", "--show-toplevel", check=False).strip() if Path(r).is_dir() else ""
            if not top:
                res.add("TSK-011", BLOCK, f"--repo {r} is not a git checkout")
                return res.finish()
            clones.append(workspace.main_clone(Path(top)))
        root = (Path(os.environ["ADLC_TASKS"]) if os.environ.get("ADLC_TASKS")
                else clones[0] / ".adlc-work" / "tasks" if clones else tasks_root())
        if not clones and root.resolve() == (CORE / "tasks").resolve() and "cache" in CORE.parts:
            res.add("TSK-011", BLOCK, "not inside a module clone: the task would land in the plugin cache and be lost on "
                    "update. Pass --repo <clone> (repeat: first = primary, rest = dependencies) or run from the clone")
            return res.finish()
        dest = root / task_id / "task-manifest.json"
        if dest.exists():
            res.add("TSK-002", BLOCK, f"{dest} already exists")
            return res.finish()
        doc = skeleton(task_id, task_type)
        if not clones and root.parent.name == ".adlc-work":          # tasks_root() picked the enclosing clone
            top = gitio.git(root.parent.parent, "rev-parse", "--show-toplevel", check=False).strip()
            if top:
                _exclude(Path(top), [".adlc-work/"])
        if clones:
            doc["scope"]["module"] = clones[0].name
            doc["scope"]["repositories"] = [{"name": c.name, "path": c.as_posix(), "role": "primary" if i == 0 else "dependency"}
                                            for i, c in enumerate(clones)]
            built = gitio.git(clones[0], "rev-parse", "HEAD", check=False).strip()
            if built:
                doc["scope"]["as_built_commit"] = built
            for c in clones:
                _exclude(c, [".adlc-work/"])
        if inherit:
            _, src, err = _load(inherit)
            if src is None:
                res.add("TSK-001", BLOCK, err)
                return res.finish()
            # B105: only the person's base-branch and worktree choice carry over. Gate and budget exceptions,
            # tracker approvals and the tracker record were decided for the other task's work.
            from .manifest import INHERITABLE_APPROVALS, INHERITABLE_GATES
            doc["approvals"] = [{**a, "inherited_from": inherit} for a in src.get("approvals") or []
                                if a.get("action") in INHERITABLE_APPROVALS and not a.get("consumed_by")]
            doc["exceptions"] = [{**e, "inherited_from": inherit} for e in src.get("exceptions") or []
                                 if e.get("gate") in INHERITABLE_GATES and not e.get("removed_at")]
            doc["inherited_from"] = inherit
        if no_ticket:
            res.add("TSK-002", BLOCK, "every task needs a ticket: --no-ticket is no longer accepted",
                    remediation="create the task without it, then link or create the ticket at INPUT_VALIDATION")
            return res.finish()
        from datetime import datetime, timezone
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if tracker_url:
            system, key = manifest.tracker_identity(tracker_url, tracker_url.rstrip("/").rsplit("/", 1)[-1])
            doc["tracker"] = {"url": tracker_url, "key": key, "linked_at": stamp}
            if system:
                doc["tracker"]["system"] = system          # B151: no command could set it afterwards
        if from_jira:
            key = from_jira.rstrip("/").rsplit("/", 1)[-1]
            doc["tracker"] = {"system": "jira", "url": from_jira, "key": key, "linked_at": stamp}
        if inherit and doc.get("tracker"):
            from .records import inherit_subtasks_waiver
            carried = inherit_subtasks_waiver(doc)
            if carried:
                res.add("TSK-004", INFO, carried)
        dest.parent.mkdir(parents=True, exist_ok=True)
        from .audit import append_or_restore, snapshot
        saved = snapshot([dest])
        dest.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        err = append_or_restore(str(dest), "task", f"created {task_id} at INTAKE", saved)
        if err:
            res.add("AUD-001", BLOCK, f"audit log could not be written: {err}")
            return res.finish()
        res.add("TSK-004", INFO, f"created {dest} at INTAKE. Conductor: `python -m adlc start --id {task_id}`. "
                f"Drive states with `python -m adlc manifest {dest} --to <STATE> [--apply]`.")
        res.inputs["manifest"] = str(dest)
        return res.finish()
    if action in {"status", "resume"}:
        if not task_id:
            res.add("TSK-001", BLOCK, "pass --id")
            return res.finish()
        path, doc, err = _load(task_id)
        if doc is None:
            res.add("TSK-001", BLOCK, err)
            return res.finish()
        res.inputs.update(manifest=str(path), state=doc.get("current_state"), outcome=doc.get("outcome"),
                          task_type=doc.get("task_type"))
        pending = [g.get("gate") for g in doc.get("gates") or [] if g.get("status") not in ("PASS", "NOT_APPLICABLE")]
        nxt = _next_state(doc)
        if action == "status":
            why = ""
            if doc.get("current_state") == "WAITING_FOR_USER":
                why = f"; waiting because resume_state is {doc.get('resume_state') or 'unset'}"
            from . import service
            live = [f.message for f in service.listing().findings if "alive" in f.message]
            running = "; running: " + (", ".join(live) if live else "no background services")
            res.add("TSK-004", INFO,
                    f"{task_id}: {doc.get('task_type')} {doc.get('current_state')} {doc.get('outcome')}; "
                    f"next={nxt or 'none'}; pending_gates={pending or 'none'}; {_budget_note(doc)}{why}{running}")
            return res.finish()
        src = doc.get("current_state")
        if src in ("WAITING_FOR_USER", "S_ESCALATE") and not doc.get("resume_state"):
            res.add("TSK-003", BLOCK, f"{src} needs manifest.resume_state before resume")
            return res.finish()
        if not nxt:
            res.add("TSK-004", INFO, f"{task_id} has no successor from {src} (terminal or blocked)")
            return res.finish()
        res.add("TSK-004", INFO,
                f"resume {task_id} -> {nxt}. Check, then apply if exit 0:\n"
                f"  python -m adlc manifest {path} --to {nxt}\n"
                f"  python -m adlc manifest {path} --to {nxt} --apply\n"
                "This does not walk the crew.")
        return res.finish()
    if action == "start":
        if not task_id:
            res.add("TSK-001", BLOCK, "pass --id")
            return res.finish()
        path, doc, err = _load(task_id)
        if doc is None:
            if task_type:
                created = run("new", task_id, task_type)
                if created.status != "PASS":
                    return created
                path, doc, err = _load(task_id)
            if doc is None:
                res.add("TSK-001", BLOCK, err)
                return res.finish()
        nxt = _next_state(doc)
        if not nxt:
            res.add("TSK-007", INFO, f"{task_id} has no successor from {doc.get('current_state')} (terminal or blocked)")
            return res.finish()
        check = manifest.transition(str(path), nxt)
        packet_hint = ""
        from .packets import PACKET_FOR, packet_path
        need = PACKET_FOR.get(nxt)
        if need:
            p = packet_path(str(path), need)
            packet_hint = f" packet packets/{need}.md: {'present' if p.is_file() else 'MISSING'}"
        res.add("TSK-007", INFO,
                f"start {task_id} is a conductor, not the crew. Next:\n"
                f"  python -m adlc manifest {path} --to {nxt}\n"
                f"  python -m adlc manifest {path} --to {nxt} --apply   # only if the check is PASS\n"
                f"check={check.status}{packet_hint}. Play the specialist for {nxt}; do not skip --apply.")
        if check.status == "FAIL":
            for f in check.findings:
                if f.severity == "BLOCK":
                    res.add(f.rule_id, BLOCK, f.message, path=f.path, evidence=f.evidence)
        return res.finish()
    if action == "export":
        if not task_id:
            res.add("TSK-001", BLOCK, "pass --id")
            return res.finish()
        if not out:
            res.add("TSK-005", BLOCK, "pass --out <dir-or-zip>")
            return res.finish()
        return _export(task_id, out, res)
    if action == "import":
        if not archive:
            res.add("TSK-005", BLOCK, "pass --from <dir-or-zip>")
            return res.finish()
        return _import(archive, task_id, res)
    res.add("TSK-002", BLOCK, f"unknown action {action!r}: list, status, resume, new, start, export, import, activate, deactivate, "
            "worktree, close, stop")
    return res.finish()
