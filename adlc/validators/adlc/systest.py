"""Which projects of a module are its system-test suites, read from the module's `.adlc/module.yaml`.

  stack.api_test: true           -> api-test
  stack.ui_test_projects: [...]  -> UI test projects (e.g. ui-test)
  stack.system_test_projects     -> any other suite folder (e.g. a DSL rig)
  stack.node_projects: [...]     -> UI source projects; a change there needs a UI test project run ("." = the repo root)

A module without these keys declares nothing, and the checks that use this stay quiet (generic modules).
A record counts for a suite by WHERE it ran (`cwd` of a `adlc run` record, `candidate` report of a regression
record), never by words in its command.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

from . import workspace
from .gitio import head, worktree_digest

CODE_TYPES = {"feature", "bug-fix", "refactor", "dependency-upgrade", "database-migration", "test-automation",
              "service-consolidation"}
# Types that must keep the observable behaviour: strict test integrity, baseline unit run, behaviour ACs (B149).
BEHAVIOUR_PRESERVING = frozenset({"refactor", "service-consolidation"})
RUN_FIELDS = ("command", "cwd", "exit_code", "started_at", "commit", "worktree_digest", "log")


def _norm(p: str | Path) -> str:
    return str(p).replace("\\", "/").rstrip("/").lower()


def _abs(p: str | Path) -> str:
    try:
        return _norm(Path(str(p)).resolve())
    except OSError:
        return _norm(p)


def module_stack(doc: dict) -> dict:
    """Merged system-test facts of every task repository that carries .adlc/module.yaml."""
    out = {"system": [], "ui": [], "node": [], "repos": []}
    for repo in (doc.get("scope") or {}).get("repositories") or []:
        if not str(repo.get("path") or ""):
            continue
        root = Path(str(repo["path"])).resolve()
        ctx = workspace.context_dir(root, doc) if root.is_dir() else None     # a task worktree's base may not carry it
        if ctx is None or not (ctx / "module.yaml").is_file():
            continue
        try:
            mod = yaml.safe_load((ctx / "module.yaml").read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        stack = mod.get("stack") if isinstance(mod.get("stack"), dict) else {}
        ui = [str(p) for p in stack.get("ui_test_projects") or []]
        system = (["api-test"] if stack.get("api_test") else []) + ui + [str(p) for p in stack.get("system_test_projects") or []]
        out["repos"].append(str(root))
        for key, vals in (("system", system), ("ui", ui), ("node", [str(p) for p in stack.get("node_projects") or []])):
            out[key] += [(str(root), v) for v in vals]
    return out


def _under(path: str, root: str, project: str) -> bool:
    full = _abs(Path(root) / project)
    return bool(path) and (_abs(path) == full or _abs(path).startswith(full + "/"))


SCRIPT_ARG = re.compile(r"[\w./\\:-]+\.(?:sh|bash|ps1|cmd|bat)\b")


def runner_for(command: str, cwd: str, project: str) -> str:
    """B127: a repository script the command runs that drives `project` (its text names the folder), e.g. the
    module's `./run-local.sh test`, which runs the api-test TestRig from the repository root. '' when none."""
    for arg in SCRIPT_ARG.findall(command or ""):
        path = Path(arg) if Path(arg).is_absolute() else Path(cwd or ".") / arg
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"(^|[/\\\"'$}\s])" + re.escape(project.strip("/")) + r"([/\\\"'\s]|$)", text, re.M):
            return arg
    return ""


def _testng_report(rec: dict) -> bool:
    paths = [str(rec.get("report") or "")] + [str(p) for p in rec.get("reports") or []]
    return any(re.search(r"(testng-results\.xml|[/\\]testng-report([/\\]|$))", p) for p in paths if p)


def ran_in(rec: dict, root: str, project: str) -> bool:
    """A `adlc run` record ran inside `project` of the repository at `root` (its cwd), or ran a repository
    script that drives `project` and kept a TestNG report (B127)."""
    if _under(str(rec.get("cwd") or ""), root, project):
        return True
    cwd = str(rec.get("cwd") or "")
    return bool(_under(cwd, root, ".") or _abs(cwd) == _abs(root)) and _testng_report(rec) and \
        bool(runner_for(str(rec.get("command") or ""), cwd, project))


def _kept_from(candidate: str, root: str, project: str) -> bool:
    """B142: the candidate is a report a suite run kept (`<task>/evidence/reports/<run>/...`, the copy regression is
    told to read), and the run record `<task>/evidence/<run>.json` that kept it ran `project` (`ran_in`).
    MOSIP-45835: `./run-local.sh test` kept testrig/ under evidence/reports/system-tests/, so REG-008 found no
    regression "inside api-test" although that run was the api-test suite."""
    p = Path(candidate)
    parts = [x.lower() for x in p.parts]
    for i in range(len(parts) - 2, 0, -1):
        if parts[i] == "reports" and parts[i - 1] == "evidence" and i + 1 < len(parts):
            evidence = Path(*p.parts[:i])
            run = p.parts[i + 1]
            try:
                rec = json.loads((evidence / f"{run}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            kept = {_abs(r) for r in rec.get("reports") or [] if isinstance(r, str)}
            return _abs(candidate) in kept and ran_in(rec, root, project)
    return False


def compared(rec: dict, root: str, project: str) -> bool:
    """The candidate report is inside `project`, and the suite run record names this checkout's HEAD.

    A report copied into the worktree from another checkout has no `tested_commit` for this HEAD.
    """
    inputs = rec.get("inputs") or {}
    cand = str(inputs.get("candidate") or "")
    if not _under(cand, root, project) and not _kept_from(cand, root, project):
        return False
    tested = str(inputs.get("tested_commit") or "")
    current = repo_head(root)
    return bool(tested) and bool(current) and tested == current


def tested_commit_from_runs(evidence_dir: str | Path, candidate: str) -> str:
    """Commit from a system-test run whose cwd is inside the candidate's checkout and matches its HEAD."""
    top = ""
    try:
        import subprocess
        top = subprocess.run(["git", "-C", str(_existing_dir(candidate)), "rev-parse", "--show-toplevel"],
                             check=False, capture_output=True, text=True, encoding="utf-8").stdout.strip()
    except OSError:
        top = ""
    current = repo_head(top) if top else ""
    if not top or not current:
        return ""
    root = Path(top).resolve()
    for path in sorted(Path(evidence_dir).glob("system-tests*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        cwd = str(rec.get("cwd") or rec.get("repo") or "")
        try:
            inside = bool(cwd) and Path(cwd).resolve().is_relative_to(root)
        except OSError:
            inside = False
        if inside and rec.get("commit") == current:
            return current
    return ""


def missing_run_fields(rec: dict) -> list[str]:
    return [k for k in RUN_FIELDS if rec.get(k) in (None, "")]


def touches(approved_paths: list[str], project: str) -> bool:
    proj = _norm(project)
    if proj in ("", "."):
        return bool(approved_paths)                      # a UI project at the repo root: every change touches it
    return any(_norm(p) == proj or _norm(p).startswith(proj + "/") for p in approved_paths or [])


def report_sha256(path: str | Path) -> str:
    """Hash of a report file, or of every file under a report folder (sorted by relative path)."""
    p = Path(path)
    h = hashlib.sha256()
    files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file()) if p.is_dir() else []
    for f in files:
        h.update(str(f.relative_to(p) if p.is_dir() else f.name).encode())
        h.update(f.read_bytes())
    return h.hexdigest() if files else ""


def _existing_dir(path: str | Path) -> Path:
    start = Path(path)
    while not start.is_dir() and start != start.parent:
        start = start.parent
    return start


def repo_head(path: str | Path) -> str:
    try:
        return head(str(_existing_dir(path))) or ""
    except Exception:  # noqa: BLE001 - not a git checkout: no commit to compare
        return ""


def repo_digest(path: str | Path) -> str:
    """worktree_digest of the checkout holding `path`: what was tested, including uncommitted changes."""
    try:
        return worktree_digest(str(_existing_dir(path))) or ""
    except Exception:  # noqa: BLE001 - not a git checkout
        return ""


def repo_dirty_paths(path: str | Path) -> list[str]:
    """dirty_paths of the checkout holding `path`, so a later check can tell an inert-only change (I140)."""
    try:
        from .gitio import dirty_paths
        return dirty_paths(str(_existing_dir(path)))
    except Exception:  # noqa: BLE001 - not a git checkout
        return []


def _only_inert_since(inputs: dict, cand: str) -> bool:
    """I140: every file changed since the record (committed, uncommitted, or uncommitted then) is inert (docs, task
    notes), so the system run it compares still describes the branch. A record without dirty_paths cannot tell."""
    if "dirty_paths" not in inputs or not inputs.get("commit"):
        return False
    try:
        from .evidence import _inert_patterns
        from .gitio import changed_files, path_ignored
        repo = str(_existing_dir(cand))
        paths = set(changed_files(repo, inputs["commit"])) | set(inputs.get("dirty_paths") or [])
        pats = _inert_patterns(repo)
    except Exception:  # noqa: BLE001 - cannot tell: stays stale
        return False
    return bool(paths) and all(path_ignored(p, pats) for p in paths)


def repo_tree(path: str | Path) -> str:
    """B215: the git tree of the checkout holding `path` as it is now (committed + uncommitted), "" if unknown."""
    try:
        from .evidence import _tree_now
        return _tree_now(str(_existing_dir(path)))
    except Exception:  # noqa: BLE001 - cannot tell: the commit and digest decide
        return ""


def stale_reason(inputs: dict) -> str:
    """Why a full-regression record no longer describes the branch, or "" when it still does."""
    cand, base = inputs.get("candidate") or "", inputs.get("baseline") or ""
    cand_report = inputs.get("candidate_copy") or cand          # hashes are of the copies under evidence/reports/
    base_report = inputs.get("baseline_copy") or base
    if not (inputs.get("baseline_sha256") and inputs.get("candidate_sha256") and inputs.get("commit")
            and inputs.get("worktree_digest")):
        return "has no report hashes / commit / worktree_digest (written by hand, or by ADLC Framework < 0.7.0)"
    if inputs["baseline_sha256"] == inputs["candidate_sha256"]:
        return "compares a report with itself"
    if report_sha256(cand_report) != inputs["candidate_sha256"] or report_sha256(base_report) != inputs["baseline_sha256"]:
        return "a report changed or is gone since the record was written"
    why = ""
    if repo_head(cand) != inputs["commit"]:
        why = f"ran at {inputs['commit'][:12]}, HEAD is now {repo_head(cand)[:12] or 'unknown'}"
    elif repo_digest(cand) != inputs["worktree_digest"]:
        why = "the uncommitted changes differ from the ones it ran on"
    if why and _only_inert_since(inputs, cand):
        return ""
    if why and inputs.get("tree") and repo_tree(cand) == inputs["tree"]:
        return ""                                  # B215: the same files, committed since: the comparison still holds
    return why
