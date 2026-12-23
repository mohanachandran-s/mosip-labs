"""The same change on another branch, without starting again (I176).

A fix finished for a release branch was run a second time from intake for develop: the same analysis, design, reviews
and tests, for a change that usually applies as it is. `adlc task port --id <new> --from <task> --to upstream/develop`
opens a short task instead. It replays the finished task's commits on the target in memory first (`git merge-tree`; no
branch, no checkout) and picks the route from what it finds:

  same      every commit applies and the functions around it read the same on both branches -> task type `port`:
            build, unit tests, secrets, change scope, then DCO on the commit. No second review.
  adapted   it applies, but a changed function reads differently on the target
  conflict  git cannot apply it by itself
            -> both are task type `port-adapted`: the above, plus one review of the differences only, and the system
            tests when the finished task ran them.

Carried over: requirements, acceptance criteria, the ticket link, the exact file list. Never carried over: a gate, a test
result, an exception, or the person's approvals (the base branch, commit and push are asked for this task).

`adlc port apply` puts the commits in the task's worktree without committing; `prove` runs the fix's own test on the
target without the fix (must fail) and with it (must pass); `check` compares again. The type only ever goes from `port`
to `port-adapted`, never back.

  PRT-001  the finished task or its commits cannot be read, or it changes several repositories      BLOCK
  PRT-002  the target already has every commit                                                      BLOCK
  PRT-003  a commit of the finished task is not in this worktree                                    BLOCK
  PRT-004  a commit conflicts and is not resolved                                                   BLOCK
  PRT-005  type `port`, but the worktree is not the finished change applied as it is                BLOCK
  PRT-006  the finished task got another commit after this port                                     BLOCK
  PRT-007  the fix is not proven on this target (`adlc port prove`), or the proof is out of date    BLOCK
  PRT-008  without the fix the test command failed before any test ran                              WARN
  PRT-009  the route and why                                                                        INFO
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import gitio, manifest, workspace
from .result import BLOCK, INFO, WARN, Result

TYPES = ("port", "port-adapted")
PROVEN_SOURCES = {"bug-fix", "bug-fix-fast", "incident"}       # a fix has a test that fails without it
REVIEWED = ("PASS", "PASS_WITH_LIMITATIONS")
ATTRIBUTES = Path(__file__).resolve().parents[2] / "core" / "port.gitattributes"
CLIP = 12000


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_port(doc: dict) -> bool:
    return (doc.get("task_type") or "") in TYPES


def _raw(repo, *args: str, stdin: bytes | None = None) -> tuple[int, bytes, str]:
    p = subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True)
    return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace").strip()


def _sha(repo, ref: str) -> str:
    return gitio.git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).strip() if ref else ""


def _change(repo, old: str, new: str, whole_functions: bool = True) -> bytes:
    """The change as text without line numbers and blob ids. With whole_functions, every function it touches is in it,
    so two equal changes were also made to equal functions. Whitespace counts (git patch-id ignores it)."""
    extra = ["-W"] if whole_functions else []
    code, out, err = _raw(repo, "-c", f"core.attributesFile={ATTRIBUTES.as_posix()}", "-c", "core.quotePath=false",
                          "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--binary", "-M", *extra, old, new)
    if code != 0:
        raise RuntimeError(f"git diff {old[:10]} {new[:10]}: {err}")
    lines = []
    for line in out.split(b"\n"):
        if line.startswith((b"index ", b"similarity index ")):
            continue
        lines.append(b"@@" if line.startswith(b"@@ ") else line)
    return b"\n".join(lines)


def _names(repo, old: str, new: str) -> list[str]:
    """Both sides of a rename are listed."""
    return sorted(set(gitio.git(repo, "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", old,
                                new).splitlines()))


# --- the finished task -----------------------------------------------------------------------------------------------

def _source_row(doc: dict) -> tuple[dict, str]:
    rows = [r for r in manifest.changed_repos(doc) if r.get("path")]
    if len(rows) > 1:
        with_branch = [r for r in rows if r.get("branch")]
        if len(with_branch) != 1:
            return {}, (f"it changes {len(rows)} repositories ({', '.join(r.get('name', '?') for r in rows)}); a port "
                        "covers one. Port each repository's commits in its own task")
        rows = with_branch
    return (rows[0], "") if rows else ({}, "it records no repository")


def source_head(clone, port: dict) -> str:
    """The finished task's newest commit: its local branch, then the pushed one, then its checkout. A branch deleted
    after the merge leaves the commit the port recorded, which is not a change."""
    branch = port.get("branch") or ""
    if branch:
        sha = _sha(clone, f"refs/heads/{branch}")
        if sha:
            return sha
        for remote in gitio.git(clone, "remote", check=False).split():
            sha = _sha(clone, f"refs/remotes/{remote}/{branch}")
            if sha:
                return sha
    return port.get("source_head") or ""


def _commits(clone, base: str, head: str) -> list[str]:
    """Oldest first. `--first-parent` leaves out what a merge of the base branch brought in."""
    return gitio.git(clone, "rev-list", "--reverse", "--first-parent", "--no-merges", f"{base}..{head}").split()


def _read_source(src: dict, given: list[str]) -> tuple[dict, str]:
    row, why = _source_row(src)
    if why:
        return {}, why
    wsp = src.get("workspace") or {}
    clone = next((Path(p) for p in (wsp.get("clone"), row.get("path")) if p and Path(p).is_dir()), None)
    if clone is None:
        return {}, f"its checkout {row.get('path')} is gone and no clone is recorded"
    clone = workspace.main_clone(gitio.top(clone))
    out = {"clone": clone, "row": row, "branch": row.get("branch") or ""}
    if not out["branch"] and Path(row["path"]).is_dir():
        name = gitio.git(row["path"], "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
        out["branch"] = "" if name == "HEAD" else name
        out["source_head"] = _sha(row["path"], "HEAD")
    out["base"] = _sha(clone, (src.get("scope") or {}).get("base_commit") or row.get("baseline_commit")
                       or row.get("base_commit") or "")
    out["source_head"] = source_head(clone, out)
    if given:
        out["commits"] = []
        for c in given:
            sha = _sha(clone, c)
            if not sha:
                return {}, f"--commit {c} is not a commit in {clone.as_posix()}"
            out["commits"].append(sha)
        out["source_head"] = out["source_head"] or out["commits"][-1]
        return out, ""
    if not out["base"]:
        return {}, "it records no base commit; name the commits: --commit <sha>, oldest first"
    if not out["source_head"]:
        return {}, f"its branch {out['branch'] or '?'} is not in {clone.as_posix()}; name the commits: --commit <sha>"
    out["commits"] = _commits(clone, out["base"], out["source_head"])
    if not out["commits"]:
        return {}, f"no commit between its base {out['base'][:10]} and {out['source_head'][:10]}; commit the change first"
    return out, ""


def _versions(repo, rev: str, files: list[str]) -> dict[str, str]:
    """The project version each build file at the root or above a changed file states at `rev`."""
    out = {}
    folders = {""} | {"/".join(f.split("/")[:n]) + "/" for f in files for n in range(1, f.count("/") + 1)}
    stated = {"pom.xml": r"<version>\s*(\d[^<\s]*)", "package.json": r'"version"\s*:\s*"(\d[^"]*)"',
              "gradle.properties": r"(?m)^version\s*=\s*(\d\S*)"}
    wanted = [folder + name for folder in sorted(folders) for name in stated]
    found: list[str] = []
    for chunk in gitio._path_chunks(wanted):
        found += gitio.git(repo, "-c", "core.quotePath=false", "ls-tree", "--name-only", "--full-tree", rev, "--", *chunk).splitlines()
    for path in found:
        hit = re.search(stated[path.rsplit("/", 1)[-1]], gitio.git(repo, "cat-file", "blob", f"{rev}:{path}", check=False))
        if hit:
            out[path] = hit.group(1)
    return out


def _foreign_versions(repo, commit: str, onto: str, files: list[str]) -> list[str]:
    """Project versions the finished branch has and the target does not, written into a line the change adds. Such a
    line applies cleanly and is still wrong on the target."""
    there, here = _versions(repo, f"{commit}^", files), _versions(repo, onto, files)
    number = lambda v: re.split(r"[-+]", v, maxsplit=1)[0]      # noqa: E731
    old = {number(v) for f, v in there.items() if f in here and number(here[f]) != number(v)} - {number(v) for v in here.values()}
    if not old:
        return []
    added = "\n".join(ln[1:] for ln in _change(repo, f"{commit}^", commit, False).decode("utf-8", "replace").splitlines()
                      if ln.startswith("+") and not ln.startswith("+++ "))
    return sorted(v for v in old if re.search(rf"(?<![\d.]){re.escape(v)}(?![\d])", added))


# --- the comparison --------------------------------------------------------------------------------------------------

def simulate(repo, commits: list[str], onto: str) -> dict:
    """Replay the commits on `onto` without touching a branch, an index or a checkout. {route, tree, rows, files}."""
    rows, files, parent = [], set(), _sha(repo, onto)
    if not parent:
        raise RuntimeError(f"{onto} is not a commit")
    for n, c in enumerate(commits):
        before = _sha(repo, f"{c}^")
        if not before:
            raise RuntimeError(f"{c[:10]} has no parent commit")
        row = {"commit": c, "subject": gitio.git(repo, "log", "-1", "--format=%s", c).strip()}
        rows.append(row)
        code, out, err = _raw(repo, "-c", "core.quotePath=false", "merge-tree", "--write-tree", "--name-only",
                              "--no-messages", f"--merge-base={before}", parent, c)
        text = out.decode("utf-8", "replace").splitlines()
        if code not in (0, 1) or not text:
            raise RuntimeError(f"git merge-tree (git 2.40 or newer): {err or 'no output'}")
        if code == 1:
            row.update(result="conflict", conflicts=sorted({p for p in text[1:] if p}))
            for later in commits[n:]:
                files.update(_names(repo, f"{later}^", later))
            files.update(row["conflicts"])
            for later in commits[n + 1:]:
                rows.append({"commit": later, "subject": gitio.git(repo, "log", "-1", "--format=%s", later).strip(),
                             "result": "after the conflict"})
            return {"route": "conflict", "tree": "", "rows": rows, "files": sorted(files)}
        tree = text[0]
        if tree == gitio.git(repo, "rev-parse", f"{parent}^{{tree}}").strip():
            row["result"] = "already there"
            continue
        node = gitio.git(repo, "-c", "user.name=adlc", "-c", "user.email=adlc@localhost", "-c", "commit.gpgsign=false",
                         "commit-tree", tree, "-p", parent, "-m", "port preview").strip()
        row["result"] = "same" if _change(repo, before, c) == _change(repo, parent, node) else "adapted"
        touched = _names(repo, parent, node)
        old = _foreign_versions(repo, c, parent, touched)
        if old:
            row.update(result="adapted", versions=old)
        files.update(touched)
        parent = node
    found = {r["result"] for r in rows}
    route = "adapted" if "adapted" in found else "same" if "same" in found else "present"
    return {"route": route, "tree": gitio.git(repo, "rev-parse", f"{parent}^{{tree}}").strip(), "rows": rows,
            "files": sorted(files)}


def _type_for(route: str, reviewed: bool) -> str:
    return "port" if route == "same" and reviewed else "port-adapted"


def _set_type(doc: dict, name: str, at_least: str = "") -> None:
    """The task type and its risk: never below the template's (MAN-013), nor below the finished task's."""
    doc["task_type"] = name
    floor = (manifest.load_template(name) or {}).get("risk_tier") or "L1"
    # tiers sort by name: L0 .. L4
    doc["risk_tier"] = max(floor, at_least or "", doc.get("risk_tier") or "")


def _tell(res: Result, sim: dict, reviewed: bool) -> None:
    for r in sim["rows"]:
        where = f": {', '.join(r['conflicts'])}" if r.get("conflicts") else \
            f": it writes {', '.join(r['versions'])}, a version the target does not have" if r.get("versions") else ""
        res.add("PRT-009", INFO, f"{r['commit'][:10]} {r['result']}{where} ({r['subject'][:80]})", evidence=r["commit"])
    text = {"same": "applies as it is, and the functions around it read the same on the target",
            "adapted": "applies, but the target differs where it matters: the differences are reviewed",
            "conflict": "does not apply by itself: resolve it in the worktree, then the differences are reviewed. When "
                        "the target needs another design, stop this task and open a normal one",
            "present": "is already on the target"}[sim["route"]]
    res.add("PRT-009", INFO, f"route {sim['route']}: the change {text}")
    if sim["route"] == "same" and not reviewed:
        res.add("PRT-009", INFO, "the finished task has no passed implementation review to rely on, so this one has its own")


# --- task port -------------------------------------------------------------------------------------------------------

def new(task_id: str | None, source_id: str | None, to: str | None, commits: list[str] | None = None) -> Result:
    """`adlc task port`: compare first, then open the short task the comparison calls for."""
    from . import task
    res = Result("task", inputs={"action": "port", "from": source_id or "", "to": to or ""})
    if not task_id or not source_id or not to:
        res.add("TSK-002", BLOCK, "pass --id <new task> --from <finished task> --to <remote/branch>")
        return res.finish()
    spath, src, err = task._load(source_id)
    if src is None:
        res.add("TSK-001", BLOCK, err)
        return res.finish()
    try:
        got, why = _read_source(src, commits or [])
        if why:
            res.add("PRT-001", BLOCK, f"{source_id}: {why}")
            return res.finish()
        clone = got["clone"]
        onto = _sha(clone, to)
        remote, _, branch = to.partition("/")
        if not onto or not branch or remote not in gitio.git(clone, "remote", check=False).split():
            res.add("TSK-002", BLOCK, f"--to {to} is not a fetched remote branch in {clone.as_posix()}",
                    remediation=f"git -C {clone.as_posix()} fetch {remote or 'upstream'}; then --to <remote>/<branch>")
            return res.finish()
        sim = simulate(clone, got["commits"], onto)
    except (RuntimeError, OSError) as e:
        res.add("PRT-001", BLOCK, f"{source_id}: {e}")
        return res.finish()
    if sim["route"] == "present":
        _tell(res, sim, True)
        res.add("PRT-002", BLOCK, f"{to} already has every commit of {source_id}: there is nothing to port")
        return res.finish()
    reviewed = (src.get("reviews") or {}).get("implementation_review") in REVIEWED
    made = task.run("new", task_id, _type_for(sim["route"], reviewed), repos=[str(clone)], porting=True)
    if made.status != "PASS":
        res.findings.extend(made.findings)
        return res.finish()
    path = made.inputs["manifest"]
    from .records import _load, _save_locked, manifest_lock
    with manifest_lock(path):
        doc = _load(path)
        _carry(doc, src, got, to, remote, branch, sim, source_id, spath)
        saved = _save_locked(path, doc, Result("task"), f"port of {source_id} to {to}: route {sim['route']}")
    if saved.status != "PASS":
        res.findings.extend(saved.findings)
        return res.finish()
    _tell(res, sim, reviewed)
    from .change_scope import SENSITIVE, _match
    asks = [f for f in sim["files"] if any(_match(f, s) for s in SENSITIVE)]
    if asks:
        res.add("PRT-009", WARN, f"these files need the person's scope_change again on this branch: {', '.join(asks)}")
    res.add("TSK-004", INFO, f"created {path} ({doc['task_type']}). Ask the person to approve the base branch {to} for this "
            f"task, then: adlc task worktree --id {task_id} --base {to} --branch <name>, and at IMPLEMENTATION: "
            f"adlc port apply --id {task_id}")
    res.inputs.update(manifest=path, route=sim["route"], task_type=doc["task_type"])
    return res.finish()


def _carry(doc: dict, src: dict, got: dict, to: str, remote: str, branch: str, sim: dict, source_id: str,
           spath: Path) -> None:
    _set_type(doc, doc["task_type"], src.get("risk_tier") or "")
    old = src.get("requirements") or {}
    doc["requirements"] = {k: v for k, v in old.items() if k in ("story_keys", "source_refs", "untrusted_input")}
    doc["requirements"].setdefault("source_refs", [])
    # what the tests proved belongs to the other branch, so an AC keeps its text and the names of its tests only
    doc["requirements"]["acceptance_criteria"] = [{k: v for k, v in ac.items() if k != "depends_on"}
                                                  for ac in old.get("acceptance_criteria") or []]
    doc["requirements"]["open_ambiguities"] = 0
    row = doc["scope"]["repositories"][0]
    row.update(name=got["row"].get("name") or row["name"], base_ref=to, base_branch=branch, upstream_remote=remote)
    if got["row"].get("upstream_repo"):
        row["upstream_repo"] = got["row"]["upstream_repo"]
    doc["scope"]["module"] = (src.get("scope") or {}).get("module") or doc["scope"]["module"]
    doc["scope"]["approved_paths"] = sim["files"]
    # HEAD of the clone says nothing about the target branch; the port is compared with the target itself
    doc["scope"].pop("as_built_commit", None)
    ticket = src.get("tracker") or {}
    if ticket.get("key") or ticket.get("url"):
        doc["tracker"] = {k: ticket[k] for k in ("system", "key", "url", "title", "issue_type", "confirmed_by")
                          if ticket.get(k)}
        doc["tracker"]["linked_at"] = _now()
    packets = spath.parent / "packets"
    reuse = [p.as_posix() for p in sorted(packets.glob("*.md"))] if packets.is_dir() else []
    ran = manifest._gate(src, "system_tests") == "PASS" or any((spath.parent / "evidence").glob("system-tests*.json"))
    doc["port"] = {
        "from_task": source_id, "from_type": src.get("task_type") or "", "to": to, "branch": got["branch"],
        "source_base": got["base"], "source_head": got["source_head"], "commits": got["commits"], "applied": [],
        "route": sim["route"], "source_reviewed": (src.get("reviews") or {}).get("implementation_review") in REVIEWED,
        "source_system_tests": bool(ran), "reuse": reuse,
    }
    if doc["port"]["from_type"] not in PROVEN_SOURCES:
        from .records import _stamp
        _stamp(doc, "reproduction", "NOT_APPLICABLE",
               f"{source_id} is a {doc['port']['from_type'] or 'task'}, not a fix: there is no failure to reproduce")


# --- in the worktree ------------------------------------------------------------------------------------------------

def _place(doc: dict) -> tuple[dict, str]:
    row = next(iter(manifest.changed_repos(doc)), {})
    if not row.get("path") or not Path(row["path"]).is_dir() or not row.get("baseline_commit"):
        return row, "the task has no worktree yet: adlc task worktree --id <task> --base <remote/branch> --branch <name>"
    return row, ""


def _onto(row: dict) -> str:
    """The target commit the branch stands on now, so a rebase or a merge of the target does not read as a difference."""
    path = row["path"]
    if row.get("base_ref") and _sha(path, row["base_ref"]):
        point = gitio.git(path, "merge-base", "HEAD", row["base_ref"], check=False).strip()
        if point:
            return point
    return row["baseline_commit"]


def later_commits(doc: dict) -> list[str]:
    """Commits the finished task got after this port. A rebased or amended copy of a known commit is not a new one."""
    port = doc.get("port") or {}
    row = next(iter(manifest.changed_repos(doc)), {})
    clone = next((p for p in ((doc.get("workspace") or {}).get("clone"), row.get("path")) if p and Path(p).is_dir()), "")
    if not clone or not port.get("source_base"):
        return []
    head = source_head(clone, port)
    known = set(port.get("commits") or [])
    if not head or head in known or head == port.get("source_head"):
        return []
    new_ones = [c for c in _commits(clone, port["source_base"], head) if c not in known]
    if not new_ones:
        return []
    old = {_change(clone, f"{c}^", c, False) for c in known if _sha(clone, f"{c}^")}
    before_port = set(_commits(clone, port["source_base"], port["source_head"])) if _sha(clone, port.get("source_head")) else set()
    return [c for c in new_ones if c not in before_port and _change(clone, f"{c}^", c, False) not in old]


def compare(doc: dict) -> tuple[str, dict, list[str]]:
    """(same | adapted, the replay on the target, files that are not what the replay gives) for the worktree now."""
    row = next(iter(manifest.changed_repos(doc)), {})
    sim = simulate(row["path"], doc["port"]["commits"], _onto(row))
    actual = gitio.worktree_tree(row["path"])
    if not actual:
        raise RuntimeError(f"the files in {row['path']} could not be read as a git tree")
    if not sim["tree"]:
        return "adapted", sim, sorted(r for s in sim["rows"] for r in s.get("conflicts") or [])
    edited = _names(row["path"], sim["tree"], actual)
    return ("same" if sim["route"] == "same" and not edited else "adapted"), sim, edited


def _by_file(change: bytes) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    name = ""
    for line in change.decode("utf-8", "replace").splitlines():
        if line.startswith("diff --git "):
            name = line.rsplit(" b/", 1)[-1]
            out[name] = []
        elif name:
            out[name].append(line)
    return out


def _differences(doc: dict, row: dict) -> str:
    """What the reviewer reads: per file, the finished change against the change here. An equal file is only named."""
    port, path = doc["port"], row["path"]
    first, last = port["commits"][0], port["commits"][-1]
    contiguous = port["commits"] == [c for c in _commits(path, f"{first}^", last)]
    if contiguous:
        there = _by_file(_change(path, f"{first}^", last, False))
    else:                                             # hand-picked commits: their changes one after another
        there = {}
        for c in port["commits"]:
            for f, lines in _by_file(_change(path, f"{c}^", c, False)).items():
                there.setdefault(f, []).extend(lines)
    here = _by_file(_change(path, _onto(row), gitio.worktree_tree(path), False))
    same, parts = [], []
    for f in sorted(set(there) | set(here)):
        a, b = there.get(f, []), here.get(f, [])
        if a == b:
            same.append(f)
            continue
        body = "\n".join(difflib.unified_diff(a, b, f"{port['from_task']}/{f}", f"{doc['task_id']}/{f}", lineterm="", n=3))
        parts.append(f"### {f}\n\n```diff\n{body}\n```\n")
    text = f"The same change as in {port['from_task']}, already reviewed there: {', '.join(same) or 'none'}\n\n"
    look = [f"{c[:10]} writes {', '.join(v)}, a version this branch does not have" for c in port["commits"]
            for v in [_foreign_versions(path, c, _onto(row), _names(path, f"{c}^", c))] if v]
    for gone in sorted(set(there) - set(here)):       # a comment in PR 2047 pointed at a document develop does not have
        named = [f for f in same if any(ln.startswith("+") and gone.rsplit("/", 1)[-1] in ln for ln in here[f])]
        if named:
            look.append(f"{', '.join(named)} names {gone}, which is not in the change here")
    if look:
        text += "Look at these although the lines are the same:\n" + "\n".join(f"- {x}" for x in look) + "\n\n"
    return text + ("\n".join(parts) if parts else "The changed lines are the same; the code around them on the target differs.\n")


def _write_packet(path: str, doc: dict, row: dict, edited: list[str]) -> list[str]:
    folder = Path(path).resolve().parent
    body = _differences(doc, row)
    full = folder / "port-differences.md"
    full.write_text(f"# {doc['task_id']}: differences from {doc['port']['from_task']}\n\n{body}", encoding="utf-8")
    port = doc["port"]
    if len(body) > CLIP:
        body = body[:CLIP] + f"\n```\n\n(cut here; the rest is in {full.as_posix()})\n"
    acs = "\n".join(f"- {a['id']}: {a['text']}" for a in doc["requirements"]["acceptance_criteria"]) or "- none recorded"
    text = (f"# IMPLEMENTATION\n\nPort of {port['from_task']} to {port['to']}. Review only the differences below: is each one "
            "right for this branch, and does the change still meet the acceptance criteria where the code around it "
            f"differs?\n\n## Acceptance criteria\n\n{acs}\n\n## Files\n\n" + "\n".join(f"- {f}" for f in doc["scope"]["approved_paths"])
            + "\n\n## Resolved or edited here\n\n" + ("\n".join(f"- {f}" for f in edited) or "- none")
            + "\n\n## Finished task\n\n" + ("\n".join(f"- {p}" for p in port.get("reuse") or []) or "- no packets")
            + f"\n\n## Differences\n\n{body}")
    packet = folder / "packets" / "IMPLEMENTATION.md"
    packet.parent.mkdir(exist_ok=True)
    packet.write_text(text, encoding="utf-8")
    (doc.get("packets") or {}).pop("IMPLEMENTATION", None)
    return [full.as_posix(), packet.as_posix()]


def _message(doc: dict, clone) -> str:
    """The commit message for COMMIT_PR: the finished commits' own words, and where each came from."""
    commits = doc["port"]["commits"]
    parts = []
    for c in commits:
        text = gitio.git(clone, "log", "-1", "--format=%B", c)
        parts.append("\n".join(ln for ln in text.splitlines() if not ln.lower().startswith("signed-off-by:")).strip())
    return "\n\n".join(parts) + "\n\n" + "\n".join(f"(cherry picked from commit {c})" for c in commits) + "\n"


def _settle(path: str, doc: dict, res: Result) -> None:
    """Compare the worktree, raise the type when it is no longer the finished change, write the reviewer's packet."""
    row = next(iter(manifest.changed_repos(doc)), {})
    now, _, edited = compare(doc)
    if doc["port"]["route"] != "conflict":
        doc["port"]["route"] = now if now == "adapted" else doc["port"]["route"]
    if doc["task_type"] == "port" and now == "adapted":
        _set_type(doc, "port-adapted")
        res.add("PRT-009", INFO, "the task is port-adapted now: the change here is not the finished one as it was, so its "
                                 "differences get a review")
    if doc["task_type"] == "port-adapted":
        for written in _write_packet(path, doc, row, edited):
            res.add("PRT-009", INFO, f"wrote {written}")


def _marked(root: Path, files: list[str]) -> list[str]:
    out = []
    for f in files:
        try:
            body = (root / f).read_bytes()
        except OSError:
            continue
        if any(ln.startswith((b"<<<<<<< ", b">>>>>>> ")) for ln in body.split(b"\n")):
            out.append(f)
    return out


def apply(path: str, resolved: bool = False) -> Result:
    """Put the commits the worktree does not have yet into it, uncommitted. Stops at a conflict; run it again with
    --resolved. Also picks up what the finished task got since (PRT-006)."""
    from .records import _load, _save_locked, manifest_lock
    res = Result("port-apply", inputs={"manifest": path})
    with manifest_lock(path):
        doc = _load(path)
        if not is_port(doc) or not doc.get("port"):
            return Result.not_run("port-apply", "not a port task (adlc task port)")
        row, why = _place(doc)
        if why:
            res.add("PRT-003", BLOCK, why)
            return res.finish()
        if doc.get("current_state") != "IMPLEMENTATION":
            res.add("PRT-003", BLOCK, f"the task is at {doc.get('current_state')}; the change goes in at IMPLEMENTATION")
            return res.finish()
        port, repo = doc["port"], row["path"]
        try:
            stuck = port.get("conflict") or {}
            if stuck:
                left = _marked(Path(repo), stuck["files"])
                if left or not resolved:
                    res.add("PRT-004", BLOCK, f"{stuck['commit'][:10]} is not resolved: {', '.join(left or stuck['files'])}",
                            remediation="edit the files, then: adlc port apply --resolved. If the target needs another "
                                        "design, stop this task and open a normal one")
                    return res.finish()
                gitio.git(repo, "add", "-A", "--", *stuck["files"])
                port["applied"].append(stuck["commit"])
                port.pop("conflict")
            fresh = later_commits(doc)
            if fresh:
                port["commits"] += fresh
                port["source_head"] = source_head(repo, port)
                files = {f for c in fresh for f in _names(repo, f"{c}^", c)}
                doc["scope"]["approved_paths"] = sorted(set(doc["scope"]["approved_paths"]) | files)
                res.add("PRT-009", INFO, f"{len(fresh)} later commit(s) of {port['from_task']} added: "
                                         + ", ".join(c[:10] for c in fresh))
            for c in [c for c in port["commits"] if c not in port["applied"]]:
                code, _, err = _raw(repo, "-c", "rerere.enabled=false", "cherry-pick", "--no-commit", c)
                if code == 0:
                    port["applied"].append(c)
                    continue
                files = gitio.git(repo, "-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U").splitlines()
                if not files:
                    res.add("PRT-003", BLOCK, f"{c[:10]} was not applied: {err[:400]}")
                    break
                port.update(conflict={"commit": c, "files": sorted(set(files))}, route="conflict")
                _set_type(doc, "port-adapted")
                res.add("PRT-004", BLOCK, f"{c[:10]} conflicts in {', '.join(sorted(set(files)))}",
                        remediation="resolve the files in the worktree, then: adlc port apply --resolved")
                break
            else:
                _settle(path, doc, res)
                note = Path(path).resolve().parent / "commit-message.md"
                note.write_text(_message(doc, repo), encoding="utf-8")
                res.add("PRT-009", INFO, f"{len(port['applied'])} commit(s) are in {repo}, not committed; the message for "
                                         f"COMMIT_PR (git commit -s -F) is {note.as_posix()}")
        except (RuntimeError, OSError) as e:
            res.add("PRT-003", BLOCK, str(e))
        # a stop at a conflict is progress to keep, so it is saved although the command reports it as BLOCK
        saved = _save_locked(path, doc, Result("port"), f"port: {len(port['applied'])} of {len(port['commits'])} commits applied")
        if saved.status != "PASS":
            res.findings.extend(saved.findings)
    return res.finish()


def check(path: str) -> Result:
    """Compare the worktree with the finished change and rewrite the reviewer's packet."""
    from .records import _load, _save_locked, manifest_lock
    res = Result("port-check", inputs={"manifest": path})
    with manifest_lock(path):
        doc = _load(path)
        if not is_port(doc) or not doc.get("port"):
            return Result.not_run("port-check", "not a port task (adlc task port)")
        _, why = _place(doc)
        if why:
            res.add("PRT-003", BLOCK, why)
            return res.finish()
        _unfinished(doc, res)
        if not res.findings:
            try:
                _settle(path, doc, res)
            except (RuntimeError, OSError) as e:
                res.add("PRT-003", BLOCK, str(e))
        if res.finish().status != "FAIL":
            saved = _save_locked(path, doc, Result("port"), f"port check: {doc['port']['route']}, {doc['task_type']}")
            if saved.status != "PASS":
                res.findings.extend(saved.findings)
    _later(path, doc, res)
    return res.finish()


# --- the proof ------------------------------------------------------------------------------------------------------

def _test_files(row: dict, onto: str) -> list[str]:
    from .coding_standards import is_test_path
    return [f for f in _names(row["path"], onto, gitio.worktree_tree(row["path"])) if is_test_path(f)]


def _digest(root: str, files: list[str]) -> str:
    h = hashlib.sha256()
    for f in files:
        p = Path(root) / f
        h.update(f.encode() + b"\0" + (hashlib.sha256(p.read_bytes()).digest() if p.is_file() else b"-"))
    return h.hexdigest()


def prove(path: str, command: list[str], cwd: str | None = None, timeout_min: float | None = None) -> Result:
    """Run the fix's test on the target without the fix, then with it. The first run is in a throwaway worktree at the
    target commit that gets only the changed test files."""
    from . import evidence
    from .records import _load, _save_locked, _stamp, manifest_lock
    res = Result("port-prove", inputs={"manifest": path, "command": " ".join(command)})
    doc = _load(path)
    if not is_port(doc) or not doc.get("port"):
        return Result.not_run("port-prove", "not a port task (adlc task port)")
    if not command:
        return Result.not_run("port-prove", "no command given (put the test command after --)")
    row, why = _place(doc)
    if why:
        res.add("PRT-003", BLOCK, why)
        return res.finish()
    _unfinished(doc, res)
    if res.findings:
        return res.finish()
    folder = Path(path).resolve().parent / "evidence"
    folder.mkdir(exist_ok=True)
    clone = Path((doc.get("workspace") or {}).get("clone") or row["path"])
    bare = clone / ".adlc-work" / "worktrees" / f"{doc['task_id']}-unfixed"
    onto = _onto(row)
    files = _test_files(row, onto)
    if not files:
        res.add("PRT-007", BLOCK, "the change has no test file, so nothing can fail without the fix",
                remediation="add the test that shows the defect, then prove it")
        return res.finish()
    recs = {}
    try:
        if bare.exists():
            _raw(clone, "worktree", "remove", "--force", str(bare))
        gitio.git(clone, "worktree", "add", "--detach", str(bare), onto)
        for f in files:
            src, dest = Path(row["path"]) / f, bare / f
            if src.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            else:
                dest.unlink(missing_ok=True)
        for name, repo in (("reproduction.json", str(bare)), ("port-test.json", row["path"])):
            out = folder / name
            out.unlink(missing_ok=True)
            ran = evidence.capture(repo, str(out), command, cwd=cwd, timeout_min=timeout_min)
            if not out.is_file():
                res.findings.extend(ran.findings)
                res.add("PRT-007", BLOCK, f"the run for evidence/{name} was not recorded")
                return res.finish()
            recs[name] = json.loads(out.read_text(encoding="utf-8"))
    except (RuntimeError, OSError, ValueError) as e:
        res.add("PRT-007", BLOCK, str(e))
        return res.finish()
    finally:
        _raw(clone, "worktree", "remove", "--force", str(bare))
    without, with_fix = (recs[n].get("exit_code") for n in ("reproduction.json", "port-test.json"))
    if without in (0, None):
        res.add("PRT-007", BLOCK, f"the test does not fail on {doc['port']['to']} without the fix (exit {without}): the "
                "defect may not exist there, or the test does not show it", path="evidence/reproduction.json",
                remediation="tell the person; do not port a fix the branch does not need")
    elif not (recs["reproduction.json"].get("cases") or {}).get("total"):
        res.add("PRT-008", WARN, "without the fix the command failed before any test was counted; check in the log that the "
                "missing fix is the reason, not the build", path="evidence/reproduction.json")
    if with_fix != 0:
        res.add("PRT-007", BLOCK, f"the test does not pass with the fix (exit {with_fix})", path="evidence/port-test.json")
    ok = not any(f.severity == BLOCK for f in res.findings)
    with manifest_lock(path):
        doc = _load(path)
        doc["port"]["proof"] = {"onto": onto, "tests": files, "tests_sha256": _digest(row["path"], files),
                                "command": " ".join(command), "at": _now()}
        _stamp(doc, "reproduction", "PASS" if ok else "FAIL",
               f"on {doc['port']['to']} {onto[:10]}: exit {without} without the fix, exit {with_fix} with it")
        saved = _save_locked(path, doc, Result("port"), f"port proof {'PASS' if ok else 'FAIL'}")
        if saved.status != "PASS":
            res.findings.extend(saved.findings)
    if ok:
        res.add("PRT-009", INFO, f"fails without the fix, passes with it ({len(files)} test file(s) on {onto[:10]})")
    return res.finish()


# --- moves ----------------------------------------------------------------------------------------------------------

def _unfinished(doc: dict, res: Result) -> None:
    port = doc["port"]
    if port.get("conflict"):
        res.add("PRT-004", BLOCK, f"{port['conflict']['commit'][:10]} is not resolved: {', '.join(port['conflict']['files'])}",
                remediation="resolve the files, then: adlc port apply --resolved")
    left = [c[:10] for c in port["commits"] if c not in port["applied"] and c != (port.get("conflict") or {}).get("commit")]
    if left:
        res.add("PRT-003", BLOCK, f"not in this worktree yet: {', '.join(left)}", remediation="adlc port apply")


def _later(path: str, doc: dict, res: Result) -> None:
    from .result import Finding
    try:
        fresh = later_commits(doc)
    except (RuntimeError, OSError) as e:
        res.add("PRT-006", WARN, f"could not check {doc['port']['from_task']} for later commits: {e}")
        return
    found = [Finding("PRT-006", BLOCK, f"{doc['port']['from_task']} got commit {c[:10]} after this port", path=c[:10],
                     remediation="back at IMPLEMENTATION: adlc port apply. Or, when this branch does not need it, the person: "
                                 f"adlc approval add --rule PRT-006 --target {c[:10]} --reason <why>") for c in fresh]
    res.findings.extend(manifest._rule_approved(path, found))


def _proof(path: str, doc: dict, row: dict, res: Result) -> None:
    if doc["port"].get("from_type") not in PROVEN_SOURCES or manifest._gate(doc, "reproduction") != "PASS":
        return                                        # a missing or failed gate is MAN-012's to report
    proof, onto = doc["port"].get("proof") or {}, _onto(row)
    why = ("the PASS was not recorded by adlc port prove" if not proof else
           f"it ran on {proof['onto'][:10]}, the branch now stands on {onto[:10]}" if proof.get("onto") != onto else
           "a test file changed since" if proof.get("tests_sha256") != _digest(row["path"], proof.get("tests") or []) else "")
    if why:
        res.add("PRT-007", BLOCK, f"the proof on this target is out of date: {why}", path="evidence/reproduction.json",
                remediation="adlc port prove -- <the test command>")


def check_move(path: str, doc: dict, to_state: str, res: Result) -> None:
    """Called for every transition of a port task."""
    src = doc.get("current_state")
    leaving = src == "IMPLEMENTATION" and to_state == "DETERMINISTIC_VALIDATION"
    if not leaving and to_state not in ("COMMIT_PR", "FINAL_REPORT"):
        return
    if not doc.get("port"):
        res.add("PRT-001", BLOCK, "a port task without its finished task: open it with adlc task port")
        return
    if to_state != "FINAL_REPORT":
        row, why = _place(doc)
        if why:
            res.add("PRT-003", BLOCK, why)
            return
        before = len(res.findings)
        _unfinished(doc, res)
        if len(res.findings) == before:
            try:
                if doc["task_type"] == "port":
                    now, _, edited = compare(doc)
                    if now != "same":
                        res.add("PRT-005", BLOCK, "this is not the finished change as it was"
                                + (f": {', '.join(edited[:8])}" if edited else ": the code around it on the target differs"),
                                remediation="adlc port check (the task becomes port-adapted and the differences get a review)")
                if to_state == "COMMIT_PR":
                    _proof(path, doc, row, res)
            except (RuntimeError, OSError) as e:
                res.add("PRT-003", BLOCK, f"the change could not be compared: {e}")
    _later(path, doc, res)


def needs_system_tests(doc: dict) -> bool:
    return doc.get("task_type") == "port-adapted" and bool((doc.get("port") or {}).get("source_system_tests"))


def show(path: str) -> Result:
    from .records import _load
    doc = _load(path)
    res = Result("port", inputs={"manifest": path})
    port = doc.get("port")
    if not port:
        return Result.not_run("port", "not a port task (adlc task port)")
    res.add("PRT-009", INFO, f"{doc['task_id']}: port of {port['from_task']} to {port['to']}, {doc['task_type']}, route "
            f"{port['route']}, {len(port['applied'])} of {len(port['commits'])} commits applied")
    if port.get("conflict"):
        res.add("PRT-004", WARN, f"{port['conflict']['commit'][:10]} conflicts in {', '.join(port['conflict']['files'])}")
    for f in port.get("reuse") or []:
        res.add("PRT-009", INFO, f"read, do not redo: {f}")
    _later(path, doc, res)
    return res.finish()
