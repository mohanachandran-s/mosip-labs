"""What a task changed, for someone who has never opened the module: how many files, of which kind, and when the work
last moved. Counted from Git and the task's own records, so nobody has to write it. Used by the Learn tab and its helper.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import learn
from .review_guide import SOURCE_EXT, _is_test

KEEP = 30                                                  # seconds one count is shown again; the page asks every 5
MOVES = {"A": "new", "M": "edited", "T": "edited", "R": "moved", "C": "new", "D": "deleted"}
# name, what it is for. The page shows them in this order.
KINDS = {
    "code": ("Program code", "What the program does when it runs."),
    "tests": ("Tests of the code", "They check the program code from the inside, while it is built."),
    "outside": ("Tests from outside", "They call the running program the way another system would."),
    "settings": ("Settings", "Values the program or its tests read, such as addresses and limits."),
    "database": ("Database scripts", "They create or change tables and data."),
    "build": ("Build files", "They say which libraries are used and how the program is put together."),
    "deploy": ("Installing on a server", "How the program is packed and started on a server."),
    "ci": ("Automatic checks", "What the code host runs on every pull request."),
    "local": ("Running it on your own computer", "Scripts and stand-ins to start and try it locally."),
    "docs": ("Documents", "Guides and notes for people."),
    "other": ("Other files", "Files that fit none of the kinds above."),
}
BUILD = ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "gradle.properties", "package.json",
         "package-lock.json", "pyproject.toml", "requirements.txt", "go.mod", "go.sum")
_seen: dict[tuple, tuple[float, dict]] = {}
_guard = threading.Lock()


def kind(path: str) -> str:
    parts = path.lower().split("/")
    name, folders = parts[-1], parts[:-1]
    if name.endswith((".md", ".adoc", ".rst")) or "docs" in folders or name.startswith(("license", "third-party-notices")):
        return "docs"
    if ".github" in folders or name in (".gitlab-ci.yml", "jenkinsfile"):
        return "ci"
    if any(p.startswith("local-") for p in folders) or name.startswith("docker-compose"):
        return "local"
    if any(p in ("helm", "deploy", "k8s", "charts") for p in folders) or name.startswith("dockerfile"):
        return "deploy"
    if any(p.startswith(("api-test", "ui-test", "apitest", "uitest")) for p in folders):
        return "outside"
    if _is_test(path):
        return "tests"
    if name in BUILD:
        return "build"
    if name.endswith(".sql"):
        return "database"
    if name.endswith((*SOURCE_EXT, ".html", ".css", ".vue")):
        return "code"
    if name.endswith((".properties", ".yml", ".yaml", ".xml", ".json", ".toml", ".ini", ".conf", ".factories")):
        return "settings"
    return "other"


def _count(root: Path, base: str) -> list[dict]:
    from .gitio import changed_files, rename_sources
    moved = set(rename_sources(root, base).values())
    return [{"path": path, "how": MOVES.get(how, "edited"), "kind": kind(path)}
            for path, how in sorted(changed_files(root, base).items()) if not (how == "D" and path in moved)]


def _others_here(task_id: str, root: Path) -> list[str]:
    """Other tasks that work in the same folder: Git cannot tell their files apart."""
    from . import task
    return sorted(name for name, _path, doc in task._iter() if name != task_id
                  for _repo, other in learn._roots(doc) if other.resolve() == root.resolve())


def _repo(doc: dict, name: str, root: Path) -> dict:
    from .brief import _base_commit
    base = _base_commit(doc, str(root))
    if not base:
        return {"repo": name, "problem": "This task did not record where it started, so its files can't be counted."}
    key = (str(doc.get("task_id")), str(root), base)
    with _guard:
        kept = _seen.get(key)
        if kept and time.monotonic() - kept[0] < KEEP:
            return kept[1]
    try:
        out = {"repo": name, "files": _count(root, base), "shared": _others_here(str(doc.get("task_id")), root)}
    except (RuntimeError, OSError):
        out = {"repo": name, "problem": "Git could not read the change."}
    with _guard:
        _seen[key] = (time.monotonic(), out)
    return out


def view(doc: dict) -> list[dict]:
    """One row per repository the task changes: {repo, total, how, kinds: [{name, about, files}], shared} or {repo, problem}."""
    roles = {str(r.get("name") or ""): r.get("role") for r in learn._rows((doc.get("scope") or {}).get("repositories"))}
    rows = []
    for name, root in learn._roots(doc):
        if roles.get(name) == "dependency":                # read, not changed
            continue
        got = _repo(doc, name, root)
        if "problem" in got:
            rows.append(got)
            continue
        files = got["files"]
        rows.append({"repo": name, "total": len(files), "shared": got["shared"],
                     "how": {h: sum(f["how"] == h for f in files) for h in ("new", "edited", "moved", "deleted")},
                     "kinds": [{"name": title, "about": about, "files": [[f["how"], f["path"]] for f in files if f["kind"] == key]}
                               for key, (title, about) in KINDS.items() if any(f["kind"] == key for f in files)]})
    return rows


def text(doc: dict, limit: int = 12000) -> str:
    """The same for the helper, which has no Git."""
    lines, names = [], []
    for row in view(doc):
        if "problem" in row:
            lines.append(f"{row['repo']}: {row['problem']}")
            continue
        lines.append(f"{row['repo']}: {row['total']} files: " + ", ".join(f"{n} {h}" for h, n in row["how"].items()))
        if row["shared"]:
            lines.append("Other tasks work in the same folder, so some may be theirs: " + ", ".join(row["shared"]))
        for k in row["kinds"]:
            lines.append(f"  {k['name']}: {len(k['files'])}")
            names += [f"{how} {path}" for how, path in k["files"]]
    out = "\n".join(lines + names) or "(not known)"
    return out if len(out) <= limit else out[:limit].rsplit("\n", 1)[0] + "\n(the list is cut here; the totals are complete)"


def progress(manifest_path: str | Path, doc: dict) -> dict:
    """Since when the task is in this step, when its work last left a trace, and the usual next step."""
    from . import task
    from .brief import handoff_path
    history = learn._rows(doc.get("state_history"))
    folder = Path(manifest_path).parent
    times = []
    for path in (Path(manifest_path), handoff_path(str(manifest_path)), folder / "usage.json", folder / "evidence"):
        try:
            times.append(path.stat().st_mtime)
        except OSError:
            continue
    try:
        following = task._next_state(doc) or ""
    except Exception:                                      # a task whose state is not in its workflow still has a page
        following = ""
    return {"since": str(history[-1].get("at") or "") if history else "",
            "worked": datetime.fromtimestamp(max(times), timezone.utc).isoformat(timespec="minutes") if times else "",
            "next": learn.STATES.get(following, "")}
