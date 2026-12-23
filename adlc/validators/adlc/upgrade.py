"""The fast dependency upgrade: a version bump is not a migration project (I174).

`dependency-upgrade` walks 21 states for every upgrade. On nine Java 25 tasks most changes were a pom.xml and one CI
file (about 55 lines), and a third of the time went to waiting for a person, a third to system tests. A
`dependency-upgrade-fast` task runs: plan -> one approval -> edit -> build, unit tests, dependency scan -> one review
-> smoke against the base (only when the shipped software changes) -> commit and PR. No impact analysis, design,
subtasks or second review.

The diff decides whether the task may stay on this path, never the agent's opinion of it:

  outside   any file that is not a build, CI, image or documentation file: the task widens to dependency-upgrade
  runtime   the software that ships may behave differently (a dependency, the Java level, a base image, a packaging
            plugin): one smoke run of the module's system suite, compared with a run on the base
  build     only plugins that check, test or publish, test-scoped dependencies, CI or docs: build and unit tests are
            enough

A change that cannot be proved `build` is `runtime`.

  adlc upgrade classify [--id T]                     the class of the change now, and why
  adlc upgrade approve  --approver <person> --base <remote>/<branch>
                                                     write the plan's approvals (plan, base, commit, push) to one file and
                                                     print the single `approval batch` command the person runs
  adlc upgrade baseline [--id T]                     a system run of the base commit's files kept by an earlier task
  adlc upgrade deps     --target <Java> [--module d] a Java level change: the level of every jar and image (javalevel.py)
  adlc upgrade widen    --reason <why>               move the task to the full dependency-upgrade path

  UPG-001  a planned or changed file is outside a fast upgrade                                     BLOCK
  UPG-002  the change cannot be read (no repository path or base commit on the task)               BLOCK
  UPG-003  leaving IMPLEMENTATION_PLAN without a person's `plan` approval                          BLOCK
  UPG-004  the class of the change, with its reasons                                               INFO
  UPG-005  recorded / written / nothing to reuse                                                   INFO
  UPG-006  the command does not fit the task (another type, a finished task, an agent as approver) BLOCK
"""
from __future__ import annotations

import hashlib
import json
import re
import shlex
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .gitio import changed_files, generated_patterns, git, path_ignored, show, top
from .result import BLOCK, INFO, Result

TASK_TYPE = "dependency-upgrade-fast"
FULL_TYPE = "dependency-upgrade"
WIDEN_FIX = "adlc upgrade widen --reason <why>: the task moves to the full dependency-upgrade path and keeps its records"
BASELINE_DAYS = 14                     # regression.user_baseline's limit: the environment moves on after that

# Build files whose change can reach the shipped software
RUNTIME_NAMES = re.compile(
    r"(?i)^(build\.gradle(\.kts)?|settings\.gradle(\.kts)?|gradle\.properties|gradle\.lockfile|[\w.-]+\.versions\.toml"
    r"|package\.json|package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml|\.nvmrc|\.node-version"
    r"|requirements[\w.-]*\.txt|constraints[\w.-]*\.txt|pyproject\.toml|poetry\.lock|uv\.lock|pipfile(\.lock)?"
    r"|go\.mod|go\.sum|\.java-version|\.sdkmanrc|dockerfile[\w.-]*|[\w-]+\.dockerfile)$")
# Files that cannot: CI, wrappers, documentation
BUILD_PATHS = [".github/workflows/**", ".github/actions/**", ".github/dependabot.yml", "renovate.json",
               ".mvn/wrapper/**", "**/gradle/wrapper/**", "gradle/wrapper/**", "**/mvnw", "**/mvnw.cmd", "**/gradlew",
               "**/gradlew.bat", "**/.gitignore", ".adlc/module.yaml"]
SOURCE = re.compile(r"(?i)(^|/)src/(main|test|it|integration-?test)/")     # a resource can carry any build file name
DOC = re.compile(r"(?i)\.(md|adoc|rst)$")

# Plugins that check, test, document or publish. Everything else (shade, assembly, war, spring-boot, code generators,
# image builders, an unknown plugin) can change what ships, so its bump is `runtime`.
CHECK_PLUGINS = {
    "maven-surefire-plugin", "maven-surefire-report-plugin", "maven-failsafe-plugin", "jacoco-maven-plugin",
    "maven-javadoc-plugin", "maven-source-plugin", "maven-gpg-plugin", "maven-checkstyle-plugin", "maven-pmd-plugin",
    "spotbugs-maven-plugin", "spotless-maven-plugin", "sonar-maven-plugin", "maven-enforcer-plugin",
    "maven-deploy-plugin", "maven-install-plugin", "maven-site-plugin", "maven-clean-plugin", "maven-release-plugin",
    "central-publishing-maven-plugin", "nexus-staging-maven-plugin", "versions-maven-plugin",
    "dependency-check-maven", "maven-project-info-reports-plugin",
}
JAVA_LEVEL = re.compile(r"(?i)^(java\.version|maven\.compiler\.(release|source|target|testRelease))$")
PROPERTY = re.compile(r"\$\{([^}]+)\}")


def is_fast(doc: dict) -> bool:
    return (doc.get("task_type") or "") == TASK_TYPE


def _norm(path: str) -> str:
    path = path.replace("\\", "/")
    return path[2:] if path.startswith("./") else path


def file_class(path: str) -> str:
    """"pom", "runtime", "build", or "outside" from the path alone."""
    path = _norm(path)
    name = path.rsplit("/", 1)[-1]
    if SOURCE.search(path):
        return "outside"
    if name == "pom.xml":
        return "pom"
    if path_ignored(path, BUILD_PATHS) or DOC.search(name):
        return "build"
    if RUNTIME_NAMES.match(name) or path.startswith(".mvn/") or "/.mvn/" in path:
        return "runtime"
    return "outside"


# --- pom.xml ---------------------------------------------------------------------------------------------------------
def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _child(el: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in el if _tag(c) == name), None)


def _value(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def _parse(text: str) -> ET.Element | None:
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        return None
    try:
        return ET.fromstring(text.encode("utf-8"))
    except (ET.ParseError, ValueError):
        return None


def _harmless_versions(root: ET.Element) -> list[ET.Element]:
    """The <version> elements whose value cannot reach the shipped software."""
    out = []
    # a managed version also reaches a module that declares the same artifact with a compile scope
    managed = {id(d) for m in root.iter() if _tag(m) == "dependencyManagement" for d in m.iter()}
    for el in root.iter():
        harmless = (_tag(el) == "plugin" and _value(_child(el, "artifactId")) in CHECK_PLUGINS) \
            or (_tag(el) == "dependency" and _value(_child(el, "scope")) == "test" and id(el) not in managed)
        version = _child(el, "version") if harmless else None
        if version is not None:
            out.append(version)
    return out


def _property_blocks(root: ET.Element) -> list[ET.Element]:
    """<properties> of the project and of its profiles; a plugin's own <properties> is configuration."""
    owners = [root] + [p for ps in root if _tag(ps) == "profiles" for p in ps if _tag(p) == "profile"]
    return [b for o in owners for b in o if _tag(b) == "properties"]


def _refs(root: ET.Element) -> tuple[set[str], set[str]]:
    """(properties used in a harmless version, properties used anywhere else)."""
    safe = {id(v) for v in _harmless_versions(root)}
    good: set[str] = set()
    other: set[str] = set()
    for el in root.iter():
        names = set(PROPERTY.findall(" ".join([el.text or "", el.tail or "", *el.attrib.values()])))
        (good if id(el) in safe else other).update(names)
    return good, other


def _shape(root: ET.Element, ignore: set[str]) -> tuple:
    """The pom without its harmless versions, the properties in `ignore`, comments and whitespace."""
    safe = {id(v) for v in _harmless_versions(root)}
    blocks = {id(b) for b in _property_blocks(root)}

    def walk(el: ET.Element) -> tuple:
        kids = tuple(walk(c) for c in el if isinstance(c.tag, str) and not (id(el) in blocks and _tag(c) in ignore))
        return (_tag(el), tuple(sorted(el.attrib.items())), "" if id(el) in safe else _value(el), kids)
    return walk(root)


def _properties(root: ET.Element) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for block in _property_blocks(root):
        for p in block:
            if _tag(p):
                out[_tag(p)] = (*out.get(_tag(p), ()), _value(p))
    return out


def pom_reason(old: str | None, new: str | None, refs: tuple[set[str], set[str]]) -> str:
    """Why the change to one pom can reach the shipped software, or "" when it provably cannot.

    `refs`: where the repository's poms use each property (`repo_refs`). A property no pom uses may still override a
    managed version of a parent BOM (`jackson.version`), so it counts as reaching the software."""
    if old is None or new is None:
        return "a pom.xml is added or removed"
    a, b = _parse(old), _parse(new)
    if a is None or b is None:
        return "the pom.xml cannot be parsed"
    before, after = _properties(a), _properties(b)
    moved = {k for k in {*before, *after} if before.get(k) != after.get(k)}
    java = sorted(k for k in moved if JAVA_LEVEL.match(k))
    if java:
        return f"the Java level changes ({', '.join(java)})"
    good, other = refs
    used = sorted(k for k in moved if k not in good or k in other)
    if used:
        return f"property {', '.join(used)} is not used only by check, test or publish versions"
    if _shape(a, moved) != _shape(b, moved):
        return "it changes more than the versions of check, test or publish plugins and test dependencies"
    return ""


def repo_refs(repo: str | Path, base: str) -> tuple[set[str], set[str]]:
    """Every property reference in the repository's poms, on the base and now. An unreadable pom hides nothing: its
    references all count as reaching the software."""
    root = top(repo)
    good: set[str] = set()
    other: set[str] = set()
    names = {n for n in git(root, "ls-files", "--cached", "--others", "--exclude-standard").splitlines()
             + git(root, "ls-tree", "-r", "--name-only", base).splitlines() if n.rsplit("/", 1)[-1] == "pom.xml"}
    for name in names:
        file = root / name
        now = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
        for text in {now, show(root, base, name) or ""} - {""}:
            tree = _parse(text)
            g, o = _refs(tree) if tree is not None else (set(), set(PROPERTY.findall(text)))
            good |= g
            other |= o
    return good, other


# --- the change ------------------------------------------------------------------------------------------------------
def classify_repo(repo: str, base: str) -> dict:
    """{"outside": [paths], "runtime": [reasons], "files": n} for one repository against its base."""
    root = top(repo)
    skip = [*generated_patterns(repo), ".adlc-work/**"]
    files = {p: s for p, s in changed_files(root, base).items() if not path_ignored(p, skip)}
    out = {"outside": [], "runtime": [], "files": len(files)}
    refs = None
    for path in sorted(files):
        kind = file_class(path)
        if kind == "outside":
            out["outside"].append(path)
        elif kind == "runtime":
            out["runtime"].append(f"{path} can change what ships")
        elif kind == "pom":
            refs = refs if refs is not None else repo_refs(root, base)
            now = root / path
            why = pom_reason(show(root, base, path),
                             now.read_text(encoding="utf-8", errors="replace") if now.is_file() else None, refs)
            if why:
                out["runtime"].append(f"{path}: {why}")
    return out


def classify(doc: dict) -> dict:
    """{"kind": build|runtime|outside|unknown, "outside": [...], "runtime": [...], "files": n, "problem": ""}"""
    from .manifest import _repo_base, changed_repos
    total = {"kind": "unknown", "outside": [], "runtime": [], "files": 0, "problem": ""}
    repos = changed_repos(doc)
    if not repos:
        total["problem"] = "the task names no repository"
        return total
    for entry in repos:
        name, path, base = entry.get("name") or "?", entry.get("path") or "", _repo_base(doc, entry)
        if not path or not Path(path).is_dir() or not base:
            total["problem"] = f"{name}: no checkout path or base commit on the task"
            return total
        try:
            one = classify_repo(path, base)
        except (RuntimeError, OSError) as e:
            total["problem"] = f"{name}: {e}"
            return total
        label = f"{name}: " if len(repos) > 1 else ""
        total["files"] += one["files"]
        for key in ("outside", "runtime"):
            total[key] += [label + item for item in one[key]]
    total["kind"] = "outside" if total["outside"] else "runtime" if total["runtime"] else "build"
    return total


def smoke_needed(doc: dict) -> bool:
    """A fast upgrade needs a smoke run unless its change is provably `build` (unreadable counts as needed)."""
    return is_fast(doc) and classify(doc)["kind"] != "build"


def _report(found: dict, res: Result) -> None:
    if found["problem"]:
        res.add("UPG-002", BLOCK, f"the change cannot be read: {found['problem']}",
                remediation="record the base with adlc task worktree --id <task> --base <ref>")
        return
    if found["outside"]:
        shown = ", ".join(found["outside"][:5]) + (f" and {len(found['outside']) - 5} more" if len(found["outside"]) > 5 else "")
        res.add("UPG-001", BLOCK, f"a fast upgrade changes only build, CI, image and documentation files, and this one "
                                  f"changes {shown}", remediation=WIDEN_FIX)
        return
    if found["kind"] == "runtime":
        shown = "; ".join(found["runtime"][:3])
        res.add("UPG-004", INFO, f"runtime change ({shown}): one smoke run of the system suite, compared with the base")
    else:
        res.add("UPG-004", INFO, "build-only change: build and unit tests are enough, no smoke run")


def _plan_approval(doc: dict) -> dict | None:
    from .manifest import APPROVAL_FIELDS, foreign
    return next((a for a in doc.get("approvals") or [] if a.get("action") == "plan"
                 and all(a.get(k) for k in APPROVAL_FIELDS) and not foreign(a)), None)


def _planned_outside(doc: dict) -> list[str]:
    return [p for p in (doc.get("scope") or {}).get("approved_paths") or [] if file_class(p) == "outside"]


def enforce(src: str | None, to_state: str, doc: dict, res: Result) -> None:
    """Called from packets.enforce for every move of a fast upgrade."""
    if src == "IMPLEMENTATION_PLAN":
        planned = _planned_outside(doc)
        if planned:
            res.add("UPG-001", BLOCK, f"the plan names files outside a fast upgrade: {', '.join(planned[:5])}",
                    remediation="name the build files (pom.xml, .github/workflows/x.yml, Dockerfile), or " + WIDEN_FIX)
        if not _plan_approval(doc):
            res.add("UPG-003", BLOCK, "a fast upgrade has no design or plan review: a person approves the plan",
                    remediation="adlc upgrade approve --approver <person> --base <remote>/<branch>, then the person runs "
                                "the approval batch it prints")
    if (src == "IMPLEMENTATION" and to_state == "DETERMINISTIC_VALIDATION") or to_state == "COMMIT_PR":
        _report(classify(doc), res)


# --- commands --------------------------------------------------------------------------------------------------------
def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _fast_only(doc: dict, res: Result) -> bool:
    if is_fast(doc):
        return True
    res.add("UPG-006", BLOCK, f"{doc.get('task_id')} is a {doc.get('task_type')} task, not {TASK_TYPE}")
    return False


def show_class(path: str) -> Result:
    res = Result("upgrade-classify", inputs={"manifest": path})
    doc = _load(path)
    if _fast_only(doc, res):
        _report(classify(doc), res)
    return res.finish()


def approve_lines(path: str, approver: str, base: str) -> Result:
    """Write every approval the plan needs to one file. Only the person's `approval batch` records them; each is
    still checked where it is used, so a commit approved here needs its gates to pass first."""
    from .records import _is_agent
    res = Result("upgrade-approve", inputs={"manifest": path, "approver": approver, "base": base})
    doc = _load(path)
    if not _fast_only(doc, res):
        return res.finish()
    if not approver or _is_agent(approver):
        res.add("UPG-006", BLOCK, "--approver names the person who approves, not an agent")
        return res.finish()
    if not base:
        res.add("UPG-006", BLOCK, "--base names the upstream base branch the person chose, e.g. upstream/develop")
        return res.finish()
    paths = (doc.get("scope") or {}).get("approved_paths") or []
    plan = Path(path).parent / "packets" / "IMPLEMENTATION_PLAN.md"
    if not paths or not plan.is_file():
        res.add("UPG-006", BLOCK, "write packets/IMPLEMENTATION_PLAN.md and scope.approved_paths first: they are what "
                                  "the person approves", remediation="adlc scope set --path pom.xml ...")
        return res.finish()
    outside = _planned_outside(doc)
    if outside:
        res.add("UPG-001", BLOCK, f"the plan names files outside a fast upgrade: {', '.join(outside[:5])}",
                remediation=WIDEN_FIX)
        return res.finish()
    from . import javalevel
    target = javalevel.check(path, doc, res, final=False)       # the person sees the jars left behind before approving
    if any(f.severity == BLOCK for f in res.findings):
        return res.finish()
    if not target:
        res.add("UPG-005", INFO, "no Java level change is recorded; if this upgrade makes one, run adlc upgrade deps first")
    from .manifest import _approval_live
    task = str(doc.get("task_id") or "")
    wanted = [("plan", "packets/IMPLEMENTATION_PLAN.md", "the versions and files in the plan"),
              ("base_branch", base, "the branch the upgrade starts from and targets"),
              ("commit_pr", task, "commit once every gate passes; build, CI, image and documentation files only"),
              ("push_and_pr", task, "push to the fork and open the PR once the commit checks pass")]
    # shlex.quote: the batch reads each line with shlex, so a name with a quote stays one word
    lines = [f"adlc approval add --id {shlex.quote(task)} --for {action} --scope {shlex.quote(scope)} "
             f"--approver {shlex.quote(approver)} --reason {shlex.quote(why)}"
             for action, scope, why in wanted
             # a commit or push approval is used up by one move; the plan and base hold for the task
             if not any(_approval_live(doc, a, action) or (action in ("plan", "base_branch") and a.get("action") == action)
                        for a in doc.get("approvals") or [])]
    if not lines:
        res.add("UPG-005", INFO, "the plan, base, commit and push are already approved")
        return res.finish()
    out = Path(path).parent / "upgrade-approvals.txt"
    out.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    for line in lines:
        res.add("UPG-005", INFO, line)
    res.add("UPG-005", INFO, "show the person the plan and these lines; they run once: adlc approval batch --id "
                             f"{shlex.quote(task)} --lines \"{out.as_posix()}\" --sha256 {digest[:12]}")
    return res.finish()


def find_baseline(path: str) -> Result:
    """A system run another task kept, of the same files as this task's base commit: compare with it, do not re-run."""
    from . import baseline
    from .manifest import _repo_base, changed_repos
    res = Result("upgrade-baseline", inputs={"manifest": path})
    doc = _load(path)
    if not _fast_only(doc, res):
        return res.finish()
    repo = next(iter(changed_repos(doc)), None) or {}
    where, base = repo.get("path") or "", _repo_base(doc, repo)
    if not where or not Path(where).is_dir() or not base:
        res.add("UPG-002", BLOCK, "no checkout path or base commit on the task")
        return res.finish()
    root, own = top(where), Path(path).resolve().parent
    oldest = datetime.now(timezone.utc) - timedelta(days=BASELINE_DAYS)
    hits = []
    for file in own.parent.glob("*/evidence/system-tests*.json"):
        if file.parent.parent == own:
            continue
        try:
            rec = json.loads(file.read_text(encoding="utf-8"))
            at = datetime.fromisoformat(str(rec.get("started_at")).replace("Z", "+00:00"))
        except (OSError, ValueError, AttributeError):
            continue
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        folder = file.parent / "reports" / file.stem
        if at < oldest or not rec.get("tree") or rec.get("switched_paths") or not rec.get("reports") or not folder.is_dir():
            continue
        if rec["tree"] == git(root, "rev-parse", f"{base}^{{tree}}", check=False).strip() \
                or baseline._why_same(rec, root, base, where):
            hits.append((at, file, folder, rec))
    if not hits:
        res.add("UPG-005", INFO, "no kept system run of the base commit's files from the last "
                                 f"{BASELINE_DAYS} days: run the suite once on the base")
        return res.finish()
    at, file, folder, rec = max(hits, key=lambda h: h[0])
    res.inputs["baseline"] = folder.as_posix()
    res.add("UPG-005", INFO, f"reuse {file.parent.parent.name}/{file.name} ({at:%Y-%m-%d %H:%M}Z), the same files as the "
                             f"base: run the branch with the same suite and environment ({rec.get('command')}), then "
                             f"adlc regression --baseline \"{folder.as_posix()}\" --candidate <branch report> --out "
                             "<task>/evidence/full-regression.json")
    return res.finish()


def widen(path: str, reason: str) -> Result:
    """Move the task to the full path. It only adds checks, so no person is asked; the commit and push approved for a
    build-file change are withdrawn, because the change is no longer that."""
    from . import manifest
    from .records import _save_locked, manifest_lock
    res = Result("upgrade-widen", inputs={"manifest": path})
    with manifest_lock(path):
        doc = _load(path)
        if not _fast_only(doc, res):
            return res.finish()
        if not reason.strip():
            res.add("UPG-006", BLOCK, "--reason says what the fast path could not cover")
            return res.finish()
        src = doc.get("current_state") or ""
        ctx = manifest.Ctx(doc)
        if src not in ctx.order or src in ("FINAL_REPORT", "DONE"):
            res.add("UPG-006", BLOCK, f"a task in {src} cannot be widened",
                    remediation="resume a waiting task first; for a finished one start a dependency-upgrade task")
            return res.finish()
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        to = src if ctx.idx(src) <= ctx.idx("INPUT_VALIDATION") else "IMPACT_ANALYSIS"
        doc.update(task_type=FULL_TYPE, current_state=to)
        for a in doc.get("approvals") or []:
            if a.get("action") in ("plan", "commit_pr", "push_and_pr") and not a.get("consumed_by"):
                a["consumed_by"] = f"widened@{at}"
        reviews = doc.setdefault("reviews", {})
        reviews["implementation_review"] = reviews["fresh_context_review"] = "NOT_STARTED"
        # these said the fast path was satisfied; the full path decides them again
        doc["gates"] = [g for g in doc.get("gates") or [] if g.get("gate") not in ("branch_environment", "quality_gate")]
        note = f"widened from {TASK_TYPE}: {reason.strip()}"
        doc.setdefault("state_history", []).append({"from": src, "to": to, "note": note, "at": at})
        doc.setdefault("usage_marks", []).append({"label": f"{src}->{to}", "at": at, "state": to})
        return _save_locked(path, doc, res, f"{doc.get('task_id')} is now {FULL_TYPE} at {to}: {reason.strip()}")
