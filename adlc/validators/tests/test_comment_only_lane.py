"""I185: a change of comments only passes build, unit, full-regression and the fresh-context review by a check."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from adlc import comment_only, gates

HEADER = "/*\n * This Source Code Form is subject to the terms of the Mozilla Public License.\n */\n"


def _git(*a):
    return subprocess.run(["git", *a], check=True, capture_output=True, text=True).stdout


def _repo(tmp_path) -> tuple[Path, str]:
    r = tmp_path / "r"
    (r / "src/main/java").mkdir(parents=True)
    _git("init", "-q", str(r))
    (r / "src/main/java/A.java").write_text(HEADER + 'class A { String u = "http://x/*y*/"; int a = 1; }\n',
                                            encoding="utf-8")
    (r / "src/main/resources").mkdir(parents=True)
    (r / "src/main/resources/app.properties").write_text("# MPL\nurl=http://h/#frag\n", encoding="utf-8")
    (r / "pom.xml").write_text("<!-- MPL -->\n<project><a>1</a></project>\n", encoding="utf-8")
    _git("-C", str(r), "add", ".")
    _git("-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x")
    return r, _git("-C", str(r), "rev-parse", "HEAD").strip()


def _strip_headers(r: Path):
    a = r / "src/main/java/A.java"
    a.write_text(a.read_text(encoding="utf-8").replace(HEADER, ""), encoding="utf-8")
    (r / "src/main/resources/app.properties").write_text("url=http://h/#frag\n", encoding="utf-8")
    (r / "pom.xml").write_text("<project><a>1</a></project>\n", encoding="utf-8")


def _doc(r: Path, base: str) -> dict:
    return {"task_id": "T", "task_type": "review-round", "current_state": "UNIT_INTEGRATION_TEST", "approvals": [],
            "scope": {"repositories": [{"name": "r", "path": r.as_posix(), "role": "primary", "baseline_commit": base}]}}


def test_header_removal_is_comments_only_and_passes_the_record_gates(tmp_path):
    r, base = _repo(tmp_path)
    _strip_headers(r)
    comments, code = comment_only.classify(str(r), base)
    assert sorted(comments) == ["pom.xml", "src/main/java/A.java", "src/main/resources/app.properties"] and not code
    d = _doc(r, base)
    assert comment_only.applies(d)
    m = tmp_path / "t" / "task-manifest.json"
    m.parent.mkdir()
    m.write_text(json.dumps(d), encoding="utf-8")
    res = gates._records("unit_tests", gates.Repo(str(m), d, d["scope"]["repositories"][0]), False)
    assert res.status == "PASS" and any(f.rule_id == "CMT-001" for f in res.findings)


def test_any_code_change_leaves_the_normal_workflow(tmp_path):
    r, base = _repo(tmp_path)
    _strip_headers(r)
    a = r / "src/main/java/A.java"
    a.write_text(a.read_text(encoding="utf-8").replace("http://x/*y*/", "http://x/*z*/"), encoding="utf-8")
    p = r / "src/main/resources/app.properties"
    p.write_text("url=http://h/#other\n", encoding="utf-8")                   # a trailing '#' is data, not a comment
    comments, code = comment_only.classify(str(r), base)
    assert set(code) == {"src/main/java/A.java", "src/main/resources/app.properties"}
    assert not comment_only.applies(_doc(r, base))                                # the real problem still runs tests
    (r / "src/main/java/B.java").write_text("class B {}\n", encoding="utf-8")
    assert "src/main/java/B.java" in comment_only.classify(str(r), base)[1]       # a new file is code


def test_no_change_is_not_the_lane(tmp_path):
    r, base = _repo(tmp_path)
    assert not comment_only.applies(_doc(r, base))


def test_a_refactor_of_comments_only_needs_no_fresh_context_review(tmp_path):
    from adlc import manifest
    r, base = _repo(tmp_path)
    d = _doc(r, base)
    d["task_type"] = "refactor"
    d["reviews"] = {"implementation_review": "PASS", "fresh_context_review": "NOT_STARTED"}
    g = {"path": "reviews.fresh_context_review", "in": ["PASS", "PASS_WITH_LIMITATIONS"]}
    W = next(c for c in vars(manifest).values() if isinstance(c, type) and hasattr(c, "holds"))
    assert not W(d).holds(g)[0]                                                    # code (no change yet): required
    _strip_headers(r)
    assert W(d).holds(g)[0]


def test_a_comment_fix_after_a_run_keeps_the_record_valid(tmp_path):
    """I192: a Javadoc fix after the suite kept nothing it tested from being the same; a code change still blocks."""
    import sys
    from adlc import evidence
    r, base = _repo(tmp_path)
    a = r / "src/main/java/A.java"
    a.write_text(a.read_text(encoding="utf-8").replace("int a = 1;", "int a = 2;"), encoding="utf-8")   # dirty, tested
    out = tmp_path / "ev" / "unit.json"
    res = evidence.capture(str(r), str(out), [sys.executable, "-c", "print('Tests run: 1, Failures: 0')"])
    assert res.status == "PASS", res.to_text()
    a.write_text("/** Javadoc fixed. */\n" + a.read_text(encoding="utf-8"), encoding="utf-8")
    after = evidence.run(str(out), str(r))
    assert any(f.rule_id == "EVD-019" and "comments" in f.message for f in after.findings), after.to_text()
    assert not any(f.rule_id == "EVD-002" for f in after.findings)
    a.write_text(a.read_text(encoding="utf-8").replace("int a = 2;", "int a = 3;"), encoding="utf-8")
    assert any(f.rule_id == "EVD-002" for f in evidence.run(str(out), str(r)).findings)   # the real problem blocks


def test_files_deleted_at_the_run_and_still_deleted_do_not_make_it_stale(tmp_path):
    """B235: the run's uncommitted work deleted a class; a later guide edit made every dirty file count as changed."""
    import sys
    from adlc import evidence
    r, base = _repo(tmp_path)
    (r / "pom.xml").unlink()                                                   # deleted by the work, before the run
    a = r / "src/main/java/A.java"
    a.write_text(a.read_text(encoding="utf-8").replace("int a = 1;", "int a = 2;"), encoding="utf-8")
    out = tmp_path / "ev" / "unit.json"
    assert evidence.capture(str(r), str(out), [sys.executable, "-c", "print(1)"]).status == "PASS"
    (r / "GUIDE.md").write_text("# guide\n", encoding="utf-8")                  # a docs edit after the run
    after = evidence.run(str(out), str(r))
    assert not any(f.rule_id == "EVD-002" for f in after.findings), after.to_text()
    (r / "pom.xml").write_text("<project/>\n", encoding="utf-8")                # the deleted file comes back
    assert any(f.rule_id == "EVD-002" for f in evidence.run(str(out), str(r)).findings)
