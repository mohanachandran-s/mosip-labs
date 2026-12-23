"""Change-scope gate: every changed file must be inside the plan's approved paths.

  SCP-001  file changed outside scope.approved_paths (no scope_change approval names it)      BLOCK
  SCP-002  sensitive path changed (CI workflows, build/deploy config, secrets-like files)      BLOCK unless approved
  SCP-003  approved path matched nothing in the change (plan and diff disagree)                INFO
  SCP-008  an ADLC or Claude Code file (.adlc/, .claude/) added or edited in a product change: they stay on the
           developer's machine (.git/info/exclude); only an approval ship_adlc_files naming it ships one (I166)  BLOCK

approved_paths are globs relative to the repository root (`**` crosses directories). A human approval with
action `scope_change` whose `scope` contains the path (or a glob matching it) covers SCP-001/SCP-002.
"""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

from .gitio import changed_files, generated_patterns, path_ignored, rename_sources
from .result import BLOCK, INFO, Result

SENSITIVE = [".github/**", "**/Dockerfile", "helm/**", "deploy/**", "**/*.env", "**/.adlc/**", "**/application-*.properties",
             "**/bootstrap*.properties", "**/settings.xml", "Jenkinsfile", "**/.gitignore",
             ".git/info/exclude", ".git/config"]


def _match(path: str, pattern: str) -> bool:
    pattern = pattern.strip().removeprefix("./")
    if "{" in pattern or "}" in pattern:
        return False
    name = path.rsplit("/", 1)[-1]
    if "/" not in pattern and (name == pattern or fnmatch.fnmatchcase(name, pattern)):
        return True
    return fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, pattern.replace("**/", "")) \
        or (pattern.endswith("/**") and path.startswith(pattern[:-3] + "/")) or path == pattern


def plan_covers(doc: dict) -> tuple[str, list[str]] | None:
    """I127: the newest live `plan` approval: (approver, the approved_paths the person saw when they approved it)."""
    for a in reversed(doc.get("approvals") or []):
        if a.get("action") == "plan" and a.get("covers") and all(a.get(k) for k in ("approver", "reason", "timestamp")):
            return a["approver"], [str(c) for c in a["covers"]]
    return None


def _named_sensitive(entry: str) -> bool:
    """A plan entry that names a sensitive area on purpose: an exact path, or `<dir>/**` where the directory itself is
    under a sensitive glob (`helm/admin-hotlist/**`, `.adlc/**`). A wide entry such as `admin/**` reaching a Dockerfile
    is not the person approving that Dockerfile."""
    entry = entry.strip().removeprefix("./")
    root = entry[:-3] if entry.endswith("/**") else entry
    if any(ch in root for ch in "*?[{"):
        return False
    if root == entry:
        return True
    return any(_match(root + "/x", s) or _match(root, s) for s in SENSITIVE)


def scope_grants(doc: dict) -> list[tuple[str, str]]:
    """(approver, glob) pairs a person granted beyond approved_paths: every scope_change item, and (I127) the entries of
    the approved plan that name a sensitive area (see _named_sensitive). HOTLIST-INTO-ADMIN needed 17 scope_change
    records, most for helm, deploy, CI and .adlc paths its approved plan already listed."""
    out = []
    for a in doc.get("approvals") or []:
        if a.get("action") == "scope_change" and all(a.get(k) for k in ("approver", "reason", "scope", "timestamp")):
            out += [(a["approver"], item) for item in str(a.get("scope", "")).replace(",", " ").split() if item]
    plan = plan_covers(doc)
    if plan:
        out += [(plan[0], c) for c in plan[1] if _named_sensitive(c)]
    return out


def run(repo: str, base: str, manifest_path: str) -> Result:
    res = Result("change-scope", inputs={"repo": repo, "base": base})
    doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    scope = doc.get("scope", {}) or {}
    approved = scope.get("approved_paths", [])
    deletions = scope.get("approved_deletions") or []
    if not approved:
        return Result.not_run("change-scope", "scope.approved_paths is empty: the plan must list what may change")
    try:
        changed = changed_files(repo, base)
        renames = rename_sources(repo, base)
    except RuntimeError as e:
        return Result.not_run("change-scope", str(e))
    rename_sources_set = set(renames.values())
    generated = generated_patterns(repo)
    grants = scope_grants(doc)
    for pattern in approved:
        if "{" in pattern or "}" in pattern:
            res.add("SCP-005", BLOCK, f"brace glob {pattern} is not supported; write one pattern per alternative",
                    path=pattern)

    def granted(path: str) -> str | None:
        for who, item in grants:
            if _match(path, item):
                return who
        return None

    used = set()
    for path, kind in sorted(changed.items()):
        if path_ignored(path, generated):
            continue
        planned_delete = kind == "D" and (path in rename_sources_set or any(_match(path, d) for d in deletions))
        look = [path]
        if path in renames:
            look.append(renames[path])
        hits = [p for p in approved if any(_match(one, p) for one in look)]
        used.update(hits)
        if not hits and not planned_delete:
            f = res.add("SCP-001", BLOCK, f"{kind} {path} is outside the approved paths", path=path,
                        remediation="impact analysis + approval scope_change naming the file, or revert it")
            f.approved_by = granted(path)
        posix = path.replace("\\", "/")
        local_tree = posix.startswith("local-dev-setup/") or "/local-dev-setup/" in f"/{posix}"
        if not path.endswith(".md") and not local_tree and any(_match(posix, s) for s in SENSITIVE):
            f = res.add("SCP-002", BLOCK, f"{kind} {path} is a CI/build/deploy/config file", path=path,
                        remediation="needs an explicit scope_change approval even when inside approved paths")
            f.approved_by = granted(path)
        if kind != "D" and not path.endswith(".md"):
            try:
                text = (Path(repo) / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if re.search(r"\bhelm\s+uninstall\b|\bkubectl\s+delete\b", text):
                f = res.add("SCP-007", BLOCK, f"{path} runs helm uninstall or kubectl delete", path=path,
                            remediation="an operator records a scope_change approval that names this file")
                f.approved_by = granted(path)
    from . import proportion
    if proportion.applies(doc):
        shipped = [(x.get("approver"), item) for x in doc.get("approvals") or []
                   if x.get("action") == "ship_adlc_files" and all(x.get(k) for k in ("approver", "reason", "scope"))
                   for item in str(x.get("scope", "")).replace(",", " ").split()]
        for path, kind in sorted(changed.items()):
            posix = "/" + path.replace("\\", "/")
            if kind == "D" or not ("/.adlc/" in posix or "/.claude/" in posix):
                continue
            f = res.add("SCP-008", BLOCK, f"{kind} {path}: ADLC and Claude Code files stay local, not in the PR",
                        path=path, remediation="git rm --cached <path>; add /.adlc/ and /.claude/ to .git/info/exclude "
                                               "(the person's line); or the person approves ship_adlc_files naming it")
            f.approved_by = next((who for who, item in shipped if _match(path, item)), None)
    for p in approved:
        if p not in used:
            res.add("SCP-003", INFO, f"approved path {p} has no change")
    res.inputs["changed_files"] = len(changed)
    res.add("SCP-004", INFO, f"diff base {base}")
    return res.finish()
