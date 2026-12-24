"""Unit-test integrity: the development counterpart of expected-diff. Compares the working tree with a base ref.

  TIN-001  test method removed (an @Test that existed on the base is gone)                      BLOCK
  TIN-002  test disabled (@Disabled / @Ignore / enabled=false / assumeTrue(false) added)         BLOCK
  TIN-003  fewer assertions in a test file than on the base                                      BLOCK
  TIN-004  test file deleted                                                                     BLOCK
  TIN-005  existing test file modified (only with --strict, e.g. a refactor)                     BLOCK
  (TIN-001, TIN-003 and TIN-004 on a file are also cleared by a person's test_change naming that file, B228)
  TIN-006  expected exception / timeout relaxed (expected=, assertThrows type, timeout raised)   WARN

Covers JUnit 4/5 and TestNG Java under src/test/; Jest/Vitest/Mocha (`__tests__/`, `*.test.*`, `*.spec.*`);
pytest (`test_*.py`, `*_test.py`, `tests/*.py`); Go (`*_test.go`). Every BLOCK except TIN-009 can be covered by an
approval record in the expected-diff format: {rule_id, target: <path>[::<method>], approver, reason, timestamp}.
TIN-009 needs a person test_change approval that names the file. TIN-010 (INFO) says the first clean pass froze the tests.
TIN-011 (INFO): a test change the approved plan covers was accepted into the freeze without a test_change (I127): a new
test under the plan's paths, a moved test that keeps every method and assertion, or a comment-only edit.
TIN-012 (INFO, I160): an existing test file only gained tests: every earlier line is kept, new test methods (with
their helpers and imports) sit between members, and no setup, fixture, extension or mock-bean wiring was added. In
strict mode that is not TIN-005, and after the freeze it is accepted without a test_change, so a test a reviewer
asks for needs no approval, and a later addition does not void an earlier one.
TIN-013 (INFO, B213): a test method renamed with the same body (code compared without comments or layout) is a
rename, not TIN-001. Brace languages only; a Python test renamed is still TIN-001.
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


# I160: what an added block may not carry, since it changes how the existing tests in the file run
SETUP = re.compile(
    r"@(?:Before|After)(?:Each|All|Class)?\b|@(?:Mock|Spy|Mockito|MockitoSpy)Bean\b|@TestPropertySource\b"
    r"|@DynamicPropertySource\b|@ContextConfiguration\b|@ActiveProfiles\b|@Import\b|@ExtendWith\b"
    r"|@RegisterExtension\b|@(?:Class)?Rule\b|@SpringBootTest\b|@WebMvcTest\b|@DataJpaTest\b|\bstatic\s*\{"
    r"|\bdef\s+(?:setUp|tearDown|setUpClass|tearDownClass|setup_method|teardown_method|setup_class|teardown_class)\b"
    r"|@pytest\.fixture\b|\b(?:beforeEach|afterEach|beforeAll|afterAll)\s*\(|\bfunc\s+TestMain\b|\bfunc\s+init\s*\(")
TEST_LINE = {".java": re.compile(r"^\s*@(?:[\w.]+\.)?Test\b"), ".go": re.compile(r"^\s*func\s+Test"),
             ".py": re.compile(r"^\s*(?:async\s+)?def\s+test_")}
JS_TEST_LINE = re.compile(r"^\s*(?:it|test)(?:\.each\([^)]*\))?\s*\(")
IMPORT_LINE = re.compile(r"^\s*(?:import\b|from\s+\S+\s+import\b|package\b)")
LITERAL = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`[^`]*`')


def _lines(src: str, path: str) -> list[str]:
    if path.endswith(".py"):
        code = re.sub(r"(?m)^\s*#.*$", "", src)
        return [ln.rstrip() for ln in code.splitlines() if ln.strip()]
    return [ln.strip() for ln in _strip_comments(src).splitlines() if ln.strip()]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def adds_only(old: str, new: str, path: str) -> list[str]:
    """I160: the test methods `new` adds when it only adds tests to `old`; [] for any other change. Every earlier line
    is kept in order; each added block sits where the file's tests sit (between members, not inside a method); none
    adds setup, fixtures, extensions or mock beans; and at least one block adds a test method."""
    import difflib
    rx = _rx(path)
    ol, nl = _lines(old, path), _lines(new, path)
    ops = difflib.SequenceMatcher(None, ol, nl, autojunk=False).get_opcodes()
    if any(tag not in ("equal", "insert") for tag, *_ in ops):
        return []
    before = set(rx["method"].findall(_strip_comments(old)))
    marker = TEST_LINE.get(Path(path).suffix, JS_TEST_LINE)
    py = path.endswith(".py")
    depth, depths = [0], set()                         # depth[k]: brace depth before old line k
    for ln in ol:
        if not py and marker.search(ln):
            depths.add(depth[-1])
        bare = LITERAL.sub('""', ln)
        depth.append(depth[-1] + bare.count("{") - bare.count("}"))
    if py:
        depths = {_indent(ln) for ln in ol if marker.search(ln)} | {0}
    def between_members(i1: int, chunk: list[str]) -> bool:
        if py:
            lead = _indent(chunk[0])
            return lead in depths and not (i1 < len(ol) and _indent(ol[i1]) > lead)
        return depth[i1] in (depths or {0})

    added: list[str] = []
    for n, (tag, i1, _i2, j1, j2) in enumerate(ops):
        if tag != "insert":
            continue
        text = "\n".join(nl[j1:j2])
        if SETUP.search(text):
            return []
        if all(IMPORT_LINE.match(ln) for ln in nl[j1:j2]):
            continue
        # a diff may place the block one closing brace early (`}` of the new test matched to the old test's `}`):
        # slide it over equal lines, within the equal runs beside it, to the place it sits between members
        lo = ops[n - 1][4] - ops[n - 1][3] if n and ops[n - 1][0] == "equal" else 0
        hi = ops[n + 1][4] - ops[n + 1][3] if n + 1 < len(ops) and ops[n + 1][0] == "equal" else 0
        ok = between_members(i1, nl[j1:j2])
        for k in range(1, hi + 1):
            if ok or nl[j1 + k - 1] != nl[j2 + k - 1]:
                break
            ok = between_members(i1 + k, nl[j1 + k:j2 + k])
        for k in range(1, lo + 1):
            if ok or nl[j1 - k] != nl[j2 - k]:
                break
            ok = between_members(i1 - k, nl[j1 - k:j2 - k])
        if not ok:
            return []                                  # inside a method or function, not between members
        added += [m for m in rx["method"].findall(text) if m not in before]
    return sorted(set(added))


def _bodies(src: str, rx: dict, path: str) -> dict[str, str]:
    """B213: {test method: its body as code (comments and layout dropped)}, for Java/JS/Go; {} for Python."""
    if path.endswith(".py"):
        return {}
    out: dict[str, str] = {}
    for m in rx["method"].finditer(src):
        start = src.find("{", m.end())
        if start < 0:
            continue
        depth, i = 0, start
        bare = LITERAL.sub(lambda t: '"' + "_" * (len(t.group(0)) - 2) + '"', src)   # same offsets, no braces
        while i < len(bare):
            depth += {"{": 1, "}": -1}.get(bare[i], 0)
            if depth == 0:
                break
            i += 1
        out[m.group(1)] = _code(src[start:i + 1])
    return out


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


def _rx(path: str) -> dict:
    return JAVA if path.endswith(".java") else PY if path.endswith(".py") else GO if path.endswith(".go") else JS


def _keep_blobs(root: Path, paths: list[str]) -> dict[str, str]:
    """I160: store the accepted bytes of frozen tests that HEAD does not hold (uncommitted work), as git blobs, so a
    later check can compare against them. Without this the frozen text of an uncommitted test was lost, and every
    later edit, a test added on a reviewer's request included, needed a test_change."""
    import subprocess
    out: dict[str, str] = {}
    for i in range(0, len(paths), 200):
        part = [p for p in paths[i:i + 200] if (root / p).is_file()]
        if not part:
            continue
        r = subprocess.run(["git", "-C", str(root), "hash-object", "-w", "--no-filters", "--", *part],
                           capture_output=True, text=True)
        ids = r.stdout.split()
        if r.returncode == 0 and len(ids) == len(part):
            out.update(zip(part, ids))
    return out


def _frozen_text(root: Path, path: str, digest: str, blob: str | None = None) -> str | None:
    """The accepted content of a frozen test, when git still holds it (the blob kept at the freeze, HEAD or the
    index) with the frozen hash."""
    import hashlib
    import subprocess
    refs = ([blob] if blob else []) + [f"HEAD:{path}", f":{path}"]
    for ref in refs:
        r = subprocess.run(["git", "-C", str(root), "cat-file", "blob", ref] if ref == blob else
                           ["git", "-C", str(root), "show", ref], capture_output=True)
        if r.returncode != 0:
            continue
        crlf = r.stdout.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")    # core.autocrlf checkouts on Windows
        if digest in (hashlib.sha256(r.stdout).hexdigest(), hashlib.sha256(crlf).hexdigest()):
            return r.stdout.decode("utf-8", errors="replace")
    return None


def _code(src: str) -> str:
    """Java/JS/Go code with `//` and `/* */` comments removed outside string literals and whitespace outside literals
    made one space. `_strip_comments` also cuts `//` inside "http://...": fine for counting asserts, wrong for saying
    an edit only touched comments, since a changed URL in an expected value would pass as a comment."""
    out, i, quote = [], 0, ""
    while i < len(src):
        ch = src[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < len(src):
                out.append(src[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            out.append(ch)
        elif src.startswith("//", i):
            while i < len(src) and src[i] != "\n":
                i += 1
            continue
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            i = len(src) if end < 0 else end + 2
            continue
        elif ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
        else:
            out.append(ch)
        i += 1
    return "".join(out).strip()


def _comment_only(old: str, new: str, path: str) -> bool:
    """Only comments or layout changed. Not for Python, where indentation is code."""
    return not path.endswith(".py") and _code(old) == _code(new)


def _keeps(old: str, new: str, path: str) -> bool:
    """Every test method and at least as many assertions, nothing newly disabled or relaxed."""
    rx = _rx(path)
    o, n = _strip_comments(old), _strip_comments(new)
    return (set(rx["method"].findall(o)) <= set(rx["method"].findall(n))
            and len(rx["assert"].findall(n)) >= len(rx["assert"].findall(o))
            and len(rx["disabled"].findall(n)) <= len(rx["disabled"].findall(o))
            and sorted(rx["relax"].findall(n)) == sorted(rx["relax"].findall(o)))


def _plan_accepts(doc: dict, root: Path, frozen: dict[str, str], now: dict[str, str],
                  blobs: dict[str, str] | None = None) -> dict[str, str]:
    """I127: test changes the approved plan already covers, so they need no test_change each. HOTLIST-INTO-ADMIN asked
    the person for 45 test_change records, almost all for tests the approved plan moved or added.

    - a new test file under the plan approval's paths (adding a test weakens nothing);
    - a frozen test moved to a new file under those paths (same name) that keeps every method and assertion, as
      git still holds the accepted content to compare;
    - a frozen test whose code is unchanged once comments are removed;
    - a frozen test that only gained tests (I160, `adds_only`), with or without a plan.
    Returns {path: why}. Any other edit or removal of an accepted test is still TIN-009."""
    from .change_scope import _match, plan_covers
    plan = plan_covers(doc)
    covered = (lambda p: any(_match(p, c) for c in plan[1])) if plan else (lambda p: False)
    out: dict[str, str] = {}
    new = [p for p in now if p not in frozen]
    for path in new:
        if covered(path):
            out[path] = f"new test under the plan approved by {plan[0]}"
    for path, digest in frozen.items():
        if now.get(path) == digest or (path not in now and not plan):
            continue                                   # unchanged, or a removal with no plan to move it under
        old = _frozen_text(root, path, digest, (blobs or {}).get(path))   # git only for the few changed files
        if old is None:
            continue
        if path in now:
            try:
                text = (root / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _comment_only(old, text, path):
                out[path] = "comment-only change"
            elif added := adds_only(old, text, path):
                out[path] = "tests added only (" + ", ".join(added) + ")"
        else:
            name = Path(path).name
            dest = [p for p in new if Path(p).name == name and p in out]
            for d in dest:
                try:
                    text = (root / d).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if _keeps(old, text, path):
                    out[path] = f"moved to {d} with every method and assertion (plan approved by {plan[0]})"
                    break
    return out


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
        blobs = freeze.get("blobs") if isinstance(freeze.get("blobs"), dict) else {}
        accepted = _plan_accepts(doc, root, frozen, now, blobs)
        for path, digest in now.items():
            if frozen.get(path) != digest:
                rec = _approval(doc, path, known)
                if rec is None and path in accepted:
                    used.append(({}, path, digest))
                    continue
                if rec is None:
                    res.add("TIN-009", BLOCK, f"test changed after it was accepted: {path}", path=path, evidence=path,
                            remediation=f"a person approves this test change: adlc approval add --for test_change --target {path} --reason \"<why>\" --approver <person>")
                else:
                    used.append((rec, path, digest))
        for path in frozen:
            if path not in now:
                rec = _approval(doc, path, known)
                if rec is None and path in accepted:
                    used.append(({}, path, None))
                    continue
                if rec is None:
                    res.add("TIN-009", BLOCK, f"accepted test removed: {path}", path=path, evidence=path,
                            remediation=f"a person approves this test change: adlc approval add --for test_change --target {path} --reason \"<why>\" --approver <person>")
                else:
                    used.append((rec, path, None))
        if used:
            # B167: an approval covers the file as it is now. Re-freeze it and use the approval up, so a later edit to the
            # same file needs a new yes (before, one test_change covered every later edit for the rest of the task).
            stamp = f"test-integrity {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}"
            for rec, path, digest in used:
                blobs.pop(path, None)
                if digest is None:
                    frozen.pop(path, None)
                else:
                    frozen[path] = digest
            blobs.update(_keep_blobs(root, [p for _, p, d in used if d is not None]))
            for rec, path, digest in used:
                if rec:
                    rec["consumed_by"] = stamp
                    rec["consumed_digest"] = digest or "removed"
            freeze["files"] = frozen
            freeze["blobs"] = blobs
            by_plan = [p for rec, p, _ in used if not rec]
            if _write(manifest_path, doc, "test-freeze", f"{len(used)} test change(s) re-frozen: "
                      + ", ".join(f"{p} ({accepted[p]})" if p in by_plan else p for _, p, _ in used), res):
                if len(used) > len(by_plan):
                    res.add("TIN-010", INFO, f"{len(used) - len(by_plan)} approved test change(s) accepted and "
                            "re-frozen; a further edit to those files needs a new test_change approval, unless it only adds tests")
                for p in by_plan:
                    res.add("TIN-011", INFO, f"{p}: {accepted[p]}; accepted into the freeze without a test_change",
                            path=p)
        return
    if any(f.severity == BLOCK and not f.approved_by for f in res.findings):
        return
    from .gitio import dirty_paths
    try:
        loose = [p for p in dirty_paths(root) if p in now]   # uncommitted tests: HEAD cannot give their text later
    except RuntimeError:
        loose = []
    doc.setdefault("scope", {})["test_freeze"] = {"files": now, "blobs": _keep_blobs(root, loose)}
    if _write(manifest_path, doc, "test-freeze", f"{len(now)} test file(s) frozen", res):
        # I89: say the freeze happened; PMS-INTO-ADMIN read _freeze's source to find out
        res.add("TIN-010", INFO, f"test tree frozen ({len(now)} file(s)): a later new, changed or deleted test is TIN-009",
                remediation="a person approves each such file: adlc approval add --for test_change --target <file> "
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
        gone = sorted(set(rx["method"].findall(o)) - set(rx["method"].findall(n)))
        renamed: dict[str, str] = {}
        if gone:
            ob, nb = _bodies(old, rx, path), _bodies(new, rx, path)
            fresh = {body: name for name, body in nb.items() if name not in ob}
            renamed = {m: fresh[ob[m]] for m in gone if ob.get(m) and ob[m] in fresh}
        for m in gone:
            if m in renamed:
                res.add("TIN-013", INFO, f"test renamed with the same body: {m} -> {renamed[m]}", path=path,
                        evidence=f"{path}::{m}")
            else:
                res.add("TIN-001", BLOCK, f"test removed: {m}", path=path, evidence=f"{path}::{m}")
        if len(rx["disabled"].findall(n)) > len(rx["disabled"].findall(o)):
            res.add("TIN-002", BLOCK, "test disabled or focused (@Disabled/@Ignore, .skip/.todo/xit, .only added)",
                    path=path, evidence=path)
        a_old, a_new = len(rx["assert"].findall(o)), len(rx["assert"].findall(n))
        if a_new < a_old:
            res.add("TIN-003", BLOCK, f"assertions {a_old} -> {a_new}", path=path, evidence=path)
        if sorted(rx["relax"].findall(n)) != sorted(rx["relax"].findall(o)):
            res.add("TIN-006", WARN, "expected-exception / timeout declarations changed", path=path, evidence=path)
        added = adds_only(old, new, path) if strict and o != n else []
        if added:
            res.add("TIN-012", INFO, f"tests added only ({', '.join(added)}); nothing earlier changed", path=path,
                    evidence=path)
        elif strict and o != n:
            # I87: name the record that clears it; a test_change approval is TIN-009's and does not clear TIN-005
            res.add("TIN-005", BLOCK, "existing test changed (strict mode: behaviour-preserving task)", path=path, evidence=path,
                    remediation=f"a person approves this edit: adlc approval add --rule TIN-005 --target {path} "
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
    _test_change_clears(manifest_path, res)
    _freeze(root, manifest_path, res)
    res.inputs["changed_test_files"] = len(changed)
    return res.finish()


CLEARED_BY_TEST_CHANGE = ("TIN-001", "TIN-003", "TIN-004")


def _test_change_clears(manifest_path: str | None, res: Result) -> None:
    """B228: a person's test_change naming a test file covers that file's removed tests, removed assertions and
    deletion (not TIN-005, which asks why behaviour is unchanged). REVIEW-ROUND-2 had 59 test_change records, and the
    fresh-context reviewer's test-integrity run still blocked 16 of those files, so the person approved them again."""
    if not manifest_path:
        return
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    named = {}
    for rec in doc.get("approvals") or []:
        if rec.get("action") == "test_change" and rec.get("approver") and rec.get("reason") \
                and not rec.get("removed_at"):
            named[str(rec.get("scope") or "").replace("\\", "/")] = rec["approver"]
    if not named:
        return
    for f in res.findings:
        if f.rule_id not in CLEARED_BY_TEST_CHANGE or f.approved_by:
            continue
        path = str(f.path or "").replace("\\", "/")
        who = named.get(path) or next((v for k, v in named.items() if k and (path.endswith("/" + k) or k.endswith("/" + path))), None)
        if who:
            f.approved_by = who
