"""B186: a run that switches a tracked file for its length (a rig's gateway mapping) and restores it afterwards."""
import sys

from test_sdlc import commit_all, git

from adlc import evidence


def ids(res):
    return {f.rule_id for f in res.findings}


def _repo(tmp_path):
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    (r / "deps" / "wiremock").mkdir(parents=True)
    git(r, "init", "-q")
    (r / "src" / "A.java").write_text("class A {}\n", encoding="utf-8")
    (r / "deps" / "wiremock" / "rig.json").write_text('{"to": "8086"}\n', encoding="utf-8")
    commit_all(r, "base")
    (r / "src" / "A.java").write_text("class A { int merged; }\n", encoding="utf-8")   # the uncommitted work
    return r


def _run(tmp_path, r, switched=None, name="system-tests-rig.json"):
    out = tmp_path / "task" / "evidence" / name
    return str(out), evidence.capture(str(r), str(out), [sys.executable, "-c", "print('ok')"], switched=switched)


def test_a_switched_and_restored_file_keeps_the_record_current(tmp_path):
    r = _repo(tmp_path)
    rig = r / "deps" / "wiremock" / "rig.json"
    rig.write_text('{"to": "8098"}\n', encoding="utf-8")                       # gateway switched for the run
    rec, res = _run(tmp_path, r, ["deps/wiremock/rig.json"])
    assert res.status == "PASS" and "EVD-024" in ids(res), res.to_text()
    git(r, "checkout", "--", "deps/wiremock/rig.json")                          # restored after the run
    res = evidence.run(rec, str(r))
    assert res.status == "PASS" and "EVD-002" not in ids(res), res.to_text()


def test_without_switched_the_same_run_is_stale(tmp_path):
    r = _repo(tmp_path)
    (r / "deps" / "wiremock" / "rig.json").write_text('{"to": "8098"}\n', encoding="utf-8")
    rec, _ = _run(tmp_path, r)
    git(r, "checkout", "--", "deps/wiremock/rig.json")
    assert "EVD-002" in ids(evidence.run(rec, str(r)))


def test_a_switched_file_left_changed_blocks(tmp_path):
    r = _repo(tmp_path)
    (r / "deps" / "wiremock" / "rig.json").write_text('{"to": "8098"}\n', encoding="utf-8")
    rec, _ = _run(tmp_path, r, ["deps/wiremock/rig.json"])
    res = evidence.run(rec, str(r))                                             # never restored
    assert res.status == "FAIL" and "EVD-024" in ids(res)


def test_any_other_change_after_the_run_still_blocks(tmp_path):
    r = _repo(tmp_path)
    (r / "deps" / "wiremock" / "rig.json").write_text('{"to": "8098"}\n', encoding="utf-8")
    rec, _ = _run(tmp_path, r, ["deps/wiremock/rig.json"])
    git(r, "checkout", "--", "deps/wiremock/rig.json")
    (r / "src" / "A.java").write_text("class A { int changedAfter; }\n", encoding="utf-8")
    res = evidence.run(rec, str(r))
    assert res.status == "FAIL" and "EVD-002" in ids(res)


def test_source_untracked_or_missing_files_cannot_be_switched(tmp_path):
    r = _repo(tmp_path)
    (r / "notes.json").write_text("{}\n", encoding="utf-8")
    for path in ("src/A.java", "notes.json", "deps/none.json"):
        _, res = _run(tmp_path, r, [path], name=f"system-tests-{path.replace('/', '-')}")
        assert res.status == "FAIL" and "EVD-024" in ids(res), path
