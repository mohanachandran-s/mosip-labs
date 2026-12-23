"""A deterministic PASS belongs to the inputs it checked and the commit it was checked at.

  MAN-020  a bound gate is PASS but its inputs_hash does not match the manifest now, or checked_at_commit
           is not the branch head; a tree gate is PASS but was not checked at the current branch head;
           a bound or tree PASS was checked by an older ADLC minor than the one running now             BLOCK

Field-bound gates (the fields hashed):
  integration_disposition  integration_dispositions
  dependencies_merged      hard_dependencies and each repository's chosen base branch

Tree gates (the input is the checkout, so the commit is the check):
  build, unit_tests, diff_coverage, deterministic_validation, coding_standards, robustness,
  requirement_fit, test_integrity, migration_pairing, dependency_security, secrets, change_scope

`adlc gates refresh` writes inputs_hash, checked_at_commit, and checker_version. COMMIT_PR refuses a
field-bound stamp whose hash no longer matches, and a stamp whose commit is not the current head when
both are known. A bound or tree PASS also needs checker_version at this ADLC's minor or newer; an older
minor, or a stamp from before the field existed, waits for `adlc gates refresh`. A tree-gate PASS counts
only when it was checked at each recorded checkout's head. A gate named
`name:repository` is that repository. An unsuffixed gate on several repositories uses checked_at_commits.
A recorded checkout whose head cannot be read does not pass. No repository on the manifest skips the
commit check. A hand-written `merged` flag is not part of the hash. Review stamps are unchanged.

Push gates (dco, branch_scope) read the commits, and the commit is made in COMMIT_PR. Leaving COMMIT_PR for
PR_CLOSEOUT needs them checked at the current head; on ARCH-REVIEW-FIXES both had passed 34 minutes before the
pushed commit existed. The post-shell hook refreshes them right after `git commit`.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .result import BLOCK

BOUND = ("integration_disposition", "dependencies_merged")
TREE = (
    "build", "unit_tests", "diff_coverage", "deterministic_validation", "coding_standards", "robustness",
    "requirement_fit", "test_integrity", "migration_pairing", "dependency_security", "secrets", "change_scope",
)

PUSH = ("dco", "branch_scope")


def _payload(doc: dict, gate: str):
    if gate == "integration_disposition":
        return doc.get("integration_dispositions") or []
    if gate == "dependencies_merged":
        repos = (doc.get("scope") or {}).get("repositories") or []
        bases = [(r.get("name") or "", r.get("path") or "", r.get("base_branch") or "") for r in repos]
        return {"hard_dependencies": doc.get("hard_dependencies") or [], "bases": bases}
    return None


def digest(doc: dict, gate: str) -> str:
    """Stable hash of the fields `gate` reads. Empty string when the gate is not bound."""
    payload = _payload(doc, gate)
    if payload is None:
        return ""
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def tree_name(gate: str) -> str:
    """The tree-gate name, including a per-repository stamp `name:repository`. Empty when it is not one."""
    if gate in TREE:
        return gate
    base, sep, repo = gate.partition(":")
    if sep and repo and base in TREE:
        return base
    return ""


def checkout_heads(doc: dict) -> list[tuple[str, str]]:
    """(repository name, HEAD) for every checkout recorded on the manifest. HEAD is "" when it cannot be read."""
    from .gitio import head
    found: list[tuple[str, str]] = []
    for r in (doc.get("scope") or {}).get("repositories") or []:
        path = r.get("path") or ""
        if not path:
            continue
        name = r.get("name") or path
        if not Path(path).is_dir():
            found.append((name, ""))
            continue
        try:
            found.append((name, head(path)))
        except (RuntimeError, OSError):
            found.append((name, ""))
    return found


def branch_head(doc: dict) -> str:
    """HEAD of the first repository checkout that can be read, or "" when none can."""
    for _, sha in checkout_heads(doc):
        if sha:
            return sha
    return ""


def _commit_mismatch(gate: str, checked: str, head_now: str, repo: str = "") -> str:
    where = checked or "nothing"
    shown = head_now or "unreadable"
    if repo:
        return f"{gate} for {repo} was checked at {where}, branch head is {shown}"
    return f"{gate} was checked at {where}, branch head is {shown}"


def _tree_stale(doc: dict, entry: dict, gate: str) -> str:
    heads = checkout_heads(doc)
    checked = entry.get("checked_at_commit") or ""
    _, _, repo = gate.partition(":")
    if repo and gate.split(":", 1)[0] in TREE:
        match = next((sha for name, sha in heads if name == repo), None)
        if match is None:
            return f"{gate} PASS has no checkout named {repo}"
        if not match or checked != match:
            return _commit_mismatch(gate, checked, match)
        return ""
    if not heads:
        return ""
    recorded = entry.get("checked_at_commits") if len(heads) > 1 else None
    if not isinstance(recorded, dict):
        recorded = {}
    for name, sha in heads:
        have = recorded.get(name) or "" if recorded else checked
        if not sha or have != sha:
            return _commit_mismatch(gate, have, sha, name if len(heads) > 1 else "")
    return ""


def _minor(version: str) -> tuple[int, int]:
    parts = []
    for piece in str(version or "0").split(".")[:2]:
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    while len(parts) < 2:
        parts.append(0)
    return parts[0], parts[1]


def checker_stale(entry: dict) -> str:
    """A PASS from an older minor, or from before checker_version, is not this ADLC's check.

    A version this process cannot read does not count as "older than everything", so a legacy PASS
    cannot slip through. A checker_version whose seal does not match was left by an older writer or
    edited by hand: it is not trusted, and it does not fail MAN-021.
    """
    from .manifest import checker_seal
    from .version import SEMVER, current
    gate = entry.get("gate") or "gate"
    now = current()
    if not SEMVER.match(now or ""):
        return f"{gate} PASS cannot be accepted: this ADLC's version could not be read"
    have = str(entry.get("checker_version") or "")
    if have and entry.get("checker_seal") != checker_seal(entry):
        have = ""
    if _minor(have) >= _minor(now):
        return ""
    shown = have or "before 1.4.0"
    return f"{gate} PASS was checked by ADLC {shown}; this ADLC is {now}"


def stale(doc: dict, entry: dict, head_commit: str | None = None) -> str:
    """Why this PASS stamp is not current, or "" when it still matches."""
    gate = entry.get("gate") or ""
    if entry.get("status") != "PASS" or (gate not in BOUND and not tree_name(gate)):
        return ""
    old = checker_stale(entry)
    if old:
        return old
    if gate in BOUND:
        want = digest(doc, gate)
        have = entry.get("inputs_hash") or ""
        if have != want:
            return (f"{gate} PASS does not match the current manifest inputs: re-run "
                    f"`adlc gates refresh` after the edit (inputs_hash)")
        head_now = branch_head(doc) if head_commit is None else head_commit
        checked = entry.get("checked_at_commit") or ""
        if head_now and checked and checked != head_now:
            return f"{gate} was checked at {checked}, branch head is {head_now}"
        return ""
    return _tree_stale(doc, entry, gate)


def enforce(doc: dict, res) -> None:
    """COMMIT_PR: a bound or tree gate's PASS counts only for the inputs and commit it recorded."""
    for entry in doc.get("gates") or []:
        why = stale(doc, entry)
        if why:
            res.add("MAN-020", BLOCK, why, remediation="adlc gates refresh --manifest <m> --all, then move again")


def push_stale(doc: dict) -> list[str]:
    """Why each push gate's PASS does not cover the commits about to be pushed. Empty when they do.

    A gate that is missing or not PASS is the transition guard's finding, not this one's. A task with several changed
    repositories is judged on its `gate:repository` stamps (MAN-007)."""
    from .manifest import changed_repos
    changed = [r for r in changed_repos(doc) if r.get("path")]
    names = {r.get("name") or r["path"] for r in changed}
    heads = [(name, sha) for name, sha in checkout_heads(doc) if name in names]
    recorded = {g.get("gate"): g for g in doc.get("gates") or []}
    out = []
    for name, sha in heads:
        for gate in PUSH:
            key = f"{gate}:{name}" if len(heads) > 1 else gate
            entry = recorded.get(key) or {}
            if entry.get("status") != "PASS":
                continue
            checked = entry.get("checked_at_commit") or ""
            if not sha or checked != sha:
                out.append(_commit_mismatch(key, checked, sha))
    return out


def enforce_push(doc: dict, res) -> None:
    """COMMIT_PR -> PR_CLOSEOUT: dco and branch_scope must have read the commits that will be pushed."""
    for why in push_stale(doc):
        res.add("MAN-020", BLOCK, why, remediation="adlc gates refresh --manifest <m> --state COMMIT_PR, then move again")
