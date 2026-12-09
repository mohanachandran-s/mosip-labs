"""Unit-test integrity: the development counterpart of expected-diff. Compares the working tree with a base ref.

  TIN-001  test method removed (an @Test that existed on the base is gone)                      BLOCK
  TIN-002  test disabled (@Disabled / @Ignore / enabled=false / assumeTrue(false) added)         BLOCK
  TIN-003  fewer assertions in a test file than on the base                                      BLOCK
  TIN-004  test file deleted                                                                     BLOCK
  TIN-005  existing test file modified (only with --strict, e.g. a refactor)                     BLOCK
  TIN-006  expected exception / timeout relaxed (expected=, assertThrows type, timeout raised)   WARN

Covers JUnit 4/5 and TestNG Java under src/test/; Jest/Vitest/Mocha (`__tests__/`, `*.test.*`, `*.spec.*`);
pytest (`test_*.py`, `*_test.py`, `tests/*.py`); Go (`*_test.go`). Every BLOCK except TIN-009 can be covered by an
approval record in the expected-diff format: {rule_id, target: <path>[::<method>], approver, reason, timestamp}.
TIN-009 needs a person test_change approval that names the file. TIN-010 (INFO) says the first clean pass froze the tests.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .expected_diff import load_approvals
from .gitio import changed_files, git, rename_sources, show, top
from .result import BLOCK, INFO, WARN, Result

TEST_FILE = re.compile(
    r"(^|/)src/test/.*\.java$|(^|/)__tests__/.*\.[cm]?[jt]sx?$|\.(test|spec)\.[cm]?[jt]sx?$"
    r"|(^|/)tests/.*\.py$|(^|/)test_[^/]+\.py$|_test\.py$|_test\.go$"
)
JAVA = {
    "method": re.compile(r"@(?:org\.junit\.(?:jupiter\.api\.)?)?Test\b[^\n]*\n(?:\s*@[^\n]*\n)*\s*(?:public\s+|protected\s+|private\s+)?"
                         r"(?:static\s+)?void\s+(\w+)\s*\("),
    "disabled": re.compile(r"@(Disabled|Ignore)\b|enabled\s*=\s*false|assumeTrue\(\s*false\s*\)"),
    "assert": re.compile(r"\b(assert\w*|verify|fail|expect\w*)\s*\("),
    "relax": re.compile(r"expected\s*=|timeout\s*=|assertThrows\s*\("),
}
JS = {  # Jest / Vitest / Mocha
    "method": re.compile(r"\b(?:it|test)(?:\.each\([^)]*\))?\s*\(\s*[\"'`]([^\"'`]+)[\"'`]"),
    "disabled": re.compile(r"\b(?:it|test|describe)\.(?:skip|todo)\s*\(|\bx(?:it|test|describe)\s*\(|\.only\s*\("),
    "assert": re.compile(r"\bexpect\s*\(|\bassert(?:\.\w+)?\s*\("),
    "relax": re.compile(r"\.toMatchSnapshot\s*\(|jest\.setTimeout|\btimeout\s*:"),
}
PY = {  # pytest / unittest
    "method": re.compile(r"\bdef\s+(test_\w+)\s*\("),
    "disabled": re.compile(r"@pytest\.mark\.(?:skip|skipif)\b|pytest\.skip\s*\(|@unittest\.skip"),
    "assert": re.compile(r"\bassert\b|\bpytest\.raises\s*\(|\bself\.assert\w+\s*\("),
    "relax": re.compile(r"pytest\.approx|timeout\s*="),
}
GO = {
    "method": re.compile(r"\bfunc\s+(Test\w+)\s*\("),
    "disabled": re.compile(r"\bt\.Skip(?:f|Now)?\s*\("),
    "assert": re.compile(r"\bt\.(?:Error|Fatal|Fail)(?:f|Now)?\s*\(|\bassert\."),
    "relax": re.compile(r"t\.Parallel\s*\("),
}


def _strip_comments(src: str) -> str:
    return re.sub(r"//[^\n]*|/\*.*?\*/", "", src, flags=re.S)


def _tree(root: Path) -> dict[str, str]:
    import hashlib
    names = [n for n in git(root, "ls-files").splitlines() if TEST_FILE.search(n)]
    names += [n for n in git(root, "ls-files", "--others", "--exclude-standard").splitlines() if TEST_FILE.search(n)]
    files: dict[str, str] = {}
    for path in sorted(set(names)):
        try:
            files[path] = hashlib.sha256((root / path).read_bytes()).hexdigest()
        except OSError:
            continue
    return files


def _approval(doc: dict, path: str, files: dict[str, str]) -> dict | None:
    """The unused test_change record naming this file. A basename counts only when it belongs to one test file."""
    base = Path(path).name
    unique = sum(Path(name).name == base for name in files) == 1
    for rec in doc.get("approvals") or []:
        if rec.get("action") != "test_change" or rec.get("consumed_by") or not rec.get("approver") or not rec.get("reason"):
            continue
        scope = str(rec.get("scope") or "")
        if scope == path or (scope == base and unique):
            return rec
    return None


def _named(doc: dict, path: str, files: dict[str, str]) -> bool:
    return _approval(doc, path, files) is not None


def _write(manifest_path: str, doc: dict, kind: str, summary: str, res: Result) -> bool:
    from .audit import append_or_restore, snapshot
    from .manifest import stamp_manifest
    target = Path(manifest_path)
    saved = snapshot([target, target.with_name(target.name + ".sha256")])
    target.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    stamp_manifest(manifest_path)
    err = append_or_restore(manifest_path, kind, summary, saved)
    if err:
        res.add("AUD-001", BLOCK, f"audit log could not be written: {err}")
    return not err


def _freeze(root: Path, manifest_path: str | None, res: Result) -> None:
    """The first clean pass freezes the test tree. A later edit needs a person approval naming the file."""
    if not manifest_path:
        return
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    now = _tree(root)
    freeze = (doc.get("scope") or {}).get("test_freeze")
    if isinstance(freeze, dict):
        frozen = freeze.get("files") if isinstance(freeze.get("files"), dict) else {}
        known = {name: "" for name in list(frozen) + list(now)}
        used: list[tuple[dict, str, str | None]] = []           # (approval, path, digest now; None = removed)
        for path, digest in now.items():
            if frozen.get(path) != digest:
                rec = _approval(doc, path, known)
                if rec is None:
                    res.add("TIN-009", BLOCK, f"test changed after it was accepted: {path}", path=path, evidence=path,
                            remediation=f"a person approves this test change: crewline approval add --for test_change --target {path} --reason \"<why>\" --approver <person>")
                else:
                    used.append((rec, path, digest))
        for path in frozen:
            if path not in now:
                rec = _approval(doc, path, known)
                if rec is None:
                    res.add("TIN-009", BLOCK, f"accepted test removed: {path}", path=path, evidence=path,
                            remediation=f"a person approves this test change: crewline approval add --for test_change --target {path} --reason \"<why>\" --approver <person>")
                else:
                    used.append((rec, path, None))
        if used:
            # B167: an approval covers the file as it is now. Re-freeze it and use the approval up, so a later edit to the
            # same file needs a new yes (before, one test_change covered every later edit for the rest of the task).
            stamp = f"test-integrity {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}"
            for rec, path, digest in used:
                if digest is None:
                    frozen.pop(path, None)
                else:
                    frozen[path] = digest
                rec["consumed_by"] = stamp
                rec["consumed_digest"] = digest or "removed"
            freeze["files"] = frozen
            if _write(manifest_path, doc, "test-freeze", f"{len(used)} approved test change(s) re-frozen: "
                      + ", ".join(p for _, p, _ in used), res):
                res.add("TIN-010", INFO, f"{len(used)} approved test change(s) accepted and re-frozen; a further edit "
                        "to those files needs a new test_change approval")
        return
    if any(f.severity == BLOCK and not f.approved_by for f in res.findings):
        return
    doc.setdefault("scope", {})["test_freeze"] = {"files": now}
    if _write(manifest_path, doc, "test-freeze", f"{len(now)} test file(s) frozen", res):
        # I89: say the freeze happened; PMS-INTO-ADMIN read _freeze's source to find out
        res.add("TIN-010", INFO, f"test tree frozen ({len(now)} file(s)): a later new, changed or deleted test is TIN-009",
                remediation="a person approves each such file: crewline approval add --for test_change --target <file> "
                            "--reason \"<why>\" --approver <person>")


def run(repo: str, base: str, approvals_file: str | None = None, strict: bool = False,
        manifest_path: str | None = None) -> Result:
    res = Result("test-integrity", inputs={"repo": repo, "base": base, "strict": strict})
    if manifest_path and not strict:
        try:
            task_type = json.loads(Path(manifest_path).read_text(encoding="utf-8")).get("task_type")
        except (OSError, ValueError):
            task_type = None
        from .systest import BEHAVIOUR_PRESERVING
        if task_type in BEHAVIOUR_PRESERVING:
            res.add("TIN-008", WARN, f"the gate runs strict for a {task_type}; rerun with --strict")
    try:
        root = top(repo)
        changed = {p: k for p, k in changed_files(repo, base).items() if TEST_FILE.search(p)}
        renames = rename_sources(repo, base)
    except RuntimeError as e:
        return Result.not_run("test-integrity", str(e))
    kept = {src for dest, src in renames.items() if TEST_FILE.search(dest)}
    for path, kind in sorted(changed.items()):
        if kind == "D" and path in kept:
            continue                                   # the rename target stays a test and carries the comparison
        old = show(root, base, renames.get(path, path))
        if old is None:
            continue                                   # a new test file can only add coverage
        if kind == "D" or not (root / path).exists():
            res.add("TIN-004", BLOCK, f"test file deleted: {path}", path=path, evidence=path)
            continue
        new = (root / path).read_text(encoding="utf-8", errors="replace")
        o, n = _strip_comments(old), _strip_comments(new)
        if path.endswith(".java"):
            rx = JAVA
        elif path.endswith(".py"):
            rx = PY
        elif path.endswith(".go"):
            rx = GO
        else:
            rx = JS
        for m in sorted(set(rx["method"].findall(o)) - set(rx["method"].findall(n))):
            res.add("TIN-001", BLOCK, f"test removed: {m}", path=path, evidence=f"{path}::{m}")
        if len(rx["disabled"].findall(n)) > len(rx["disabled"].findall(o)):
            res.add("TIN-002", BLOCK, "test disabled or focused (@Disabled/@Ignore, .skip/.todo/xit, .only added)",
                    path=path, evidence=path)
        a_old, a_new = len(rx["assert"].findall(o)), len(rx["assert"].findall(n))
        if a_new < a_old:
            res.add("TIN-003", BLOCK, f"assertions {a_old} -> {a_new}", path=path, evidence=path)
        if sorted(rx["relax"].findall(n)) != sorted(rx["relax"].findall(o)):
            res.add("TIN-006", WARN, "expected-exception / timeout declarations changed", path=path, evidence=path)
        if strict and o != n:
            # I87: name the record that clears it; a test_change approval is TIN-009's and does not clear TIN-005
            res.add("TIN-005", BLOCK, "existing test changed (strict mode: behaviour-preserving task)", path=path, evidence=path,
                    remediation=f"a person approves this edit: crewline approval add --rule TIN-005 --target {path} "
                                "--reason \"<why behaviour is unchanged>\" --approver <person> (a test_change approval "
                                "does not clear TIN-005)")
    try:
        approvals = load_approvals(approvals_file)
    except (OSError, ValueError) as e:
        res.add("TIN-007", BLOCK, str(e), path=approvals_file or "")
        return res.finish()
    for appr in approvals:
        if str(appr.get("status", "")).upper().startswith(("SUPERSEDED", "REVOKED")):
            continue
        for f in res.findings:
            if f.rule_id == "TIN-009":
                continue
            if f.rule_id == appr.get("rule_id") and appr.get("target") in (f.evidence, f.path) \
                    and appr.get("approver") and appr.get("reason"):
                f.approved_by = appr["approver"]
    _freeze(root, manifest_path, res)
    res.inputs["changed_test_files"] = len(changed)
    return res.finish()
