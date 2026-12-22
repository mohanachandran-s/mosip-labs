"""I140: a record goes stale only when one of its own inputs changes.

SYNCDATA-INTO-ADMIN: a two-line change to API-test rig YAMLs (api-test/ only) staled the unit, component and build
records of admin-service (`mvn -f admin/pom.xml`), and docs-only guide edits staled the full-regression record, so
the ~20 minute Maven chain and both rigs ran again for changes no test of theirs could see.
"""
import json
import sys
from pathlib import Path

from test_sdlc import commit_all, git, ids  # noqa: F401

from adlc import evidence, systest


def _repo(tmp_path):
    r = tmp_path / "repo"
    for d in ("admin/src", "api-test/config", "docs"):
        (r / d).mkdir(parents=True)
    git(r, "init", "-q")
    (r / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (r / "admin" / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (r / "admin" / "src" / "A.java").write_text("class A {}\n", encoding="utf-8")
    (r / "api-test" / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    (r / "api-test" / "config" / "UserDetails.yml").write_text("user: a\n", encoding="utf-8")
    (r / "docs" / "guide.md").write_text("# guide\n", encoding="utf-8")
    (r / ".gitignore").write_text("target/\n", encoding="utf-8")
    commit_all(r, "base")
    return r


def _record(tmp_path, r, kind="unit", argv=None):
    out = tmp_path / "task" / "evidence" / f"{kind}.json"
    res = evidence.capture(str(r), str(out), [sys.executable, "-c", "print('ok')"])
    assert res.status == "PASS", res.to_text()
    d = json.loads(out.read_text(encoding="utf-8"))          # as `adlc run --kind <kind> -- mvn -f admin/pom.xml` writes it
    d.update(kind=kind, argv=argv or ["mvn", "-B", "-f", "admin/pom.xml", "-pl", "admin-service", "test"], cwd=str(r))
    out.write_text(json.dumps(d), encoding="utf-8")
    return str(out)


def _edit(r, rel, text="changed\n"):
    (r / rel).write_text(text, encoding="utf-8")


def test_a_rig_file_outside_the_built_module_keeps_unit_build_and_component_valid(tmp_path):
    r = _repo(tmp_path)
    recs = [_record(tmp_path, r, kind) for kind in ("unit", "build", "component")]
    _edit(r, "api-test/config/UserDetails.yml", "user: b\n")
    for rec in recs:
        res = evidence.run(rec, str(r))
        assert res.status == "PASS" and "EVD-019" in ids(res) and "EVD-002" not in ids(res), res.to_text()
        assert "outside admin/" in res.to_text()


def test_a_change_inside_the_module_is_stale_and_named(tmp_path):
    r = _repo(tmp_path)
    rec = _record(tmp_path, r)
    _edit(r, "api-test/config/UserDetails.yml")
    _edit(r, "admin/src/A.java", "class A { int x; }\n")
    res = evidence.run(rec, str(r))
    assert "EVD-002" in ids(res) and "changed inputs: admin/src/A.java" in res.to_text()
    assert "UserDetails" not in res.to_text().split("changed inputs:")[1]


def test_any_pom_stays_an_input(tmp_path):
    for pom in ("pom.xml", "api-test/pom.xml"):
        r = _repo(tmp_path / pom.replace("/", "-"))
        rec = _record(tmp_path / pom.replace("/", "-"), r)
        _edit(r, pom, "<project><parent/></project>\n")
        assert "EVD-002" in ids(evidence.run(rec, str(r))), pom


def test_a_system_run_is_not_scoped_to_a_folder(tmp_path):
    r = _repo(tmp_path)
    rec = _record(tmp_path, r, "system", ["mvn", "-f", "admin/pom.xml", "test"])
    _edit(r, "api-test/config/UserDetails.yml")
    assert "EVD-002" in ids(evidence.run(rec, str(r)))


def test_a_run_of_the_whole_repository_reads_everything(tmp_path):
    r = _repo(tmp_path)
    rec = _record(tmp_path, r, "unit", ["mvn", "-B", "test"])          # cwd = repository root
    _edit(r, "api-test/config/UserDetails.yml")
    assert "EVD-002" in ids(evidence.run(rec, str(r)))


def _regression_inputs(r, tmp_path, with_paths=True):
    rep = tmp_path / "reports"
    rep.mkdir(exist_ok=True)
    (rep / "base.xml").write_text("<testng-results total='1'/>\n", encoding="utf-8")
    cand = r / "api-test" / "target" / "testng-results.xml"          # a rig report: ignored, never committed
    cand.parent.mkdir(parents=True, exist_ok=True)
    cand.write_text("<testng-results total='2'/>\n", encoding="utf-8")
    inputs = {"baseline": str(rep / "base.xml"), "candidate": str(cand),
              "baseline_sha256": systest.report_sha256(rep / "base.xml"), "candidate_sha256": systest.report_sha256(cand),
              "commit": systest.repo_head(cand), "worktree_digest": systest.repo_digest(cand)}
    if with_paths:
        inputs["dirty_paths"] = systest.repo_dirty_paths(cand)
    return inputs


def test_a_docs_only_edit_keeps_the_full_regression_record(tmp_path):
    r = _repo(tmp_path)
    inputs = _regression_inputs(r, tmp_path)
    assert systest.stale_reason(inputs) == ""
    _edit(r, "docs/guide.md", "# guide\nround 9\n")
    commit_all(r, "guide")
    assert systest.stale_reason(inputs) == ""
    _edit(r, "admin/src/A.java", "class A { int y; }\n")
    assert systest.stale_reason(inputs) != ""


def test_an_old_regression_record_without_dirty_paths_stays_strict(tmp_path):
    r = _repo(tmp_path)
    inputs = _regression_inputs(r, tmp_path, with_paths=False)
    _edit(r, "docs/guide.md", "# guide\nround 9\n")
    assert systest.stale_reason(inputs) != ""
