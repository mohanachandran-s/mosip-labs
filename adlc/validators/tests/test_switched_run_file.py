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
    assert res.status == "PASS" and "EVD-025" in ids(res), res.to_text()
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
    assert res.status == "FAIL" and "EVD-025" in ids(res)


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
        assert res.status == "FAIL" and "EVD-025" in ids(res), path


def _branch_changes_the_mapping(r):
    """The task's own change to the gateway file, staged (as a merge in progress is), and then the rig switch."""
    rig = r / "deps" / "wiremock" / "rig.json"
    rig.write_text('{"to": "8086", "stubs": 4}\n', encoding="utf-8")
    git(r, "add", "deps/wiremock/rig.json")
    rig.write_text('{"to": "8098", "stubs": 4}\n', encoding="utf-8")       # switched before `adlc run`
    return rig


def test_a_file_the_branch_changes_is_checked_against_its_staged_content(tmp_path):
    r = _repo(tmp_path)
    rig = _branch_changes_the_mapping(r)
    rec, res = _run(tmp_path, r, ["deps/wiremock/rig.json"])
    assert res.status == "PASS", res.to_text()
    rig.write_text('{"to": "8086", "stubs": 4}\n', encoding="utf-8")       # gateway switched back
    res = evidence.run(rec, str(r))
    assert res.status == "PASS" and "EVD-025" in ids(res), res.to_text()


def test_restoring_to_head_instead_of_the_branch_version_blocks(tmp_path):
    r = _repo(tmp_path)
    rig = _branch_changes_the_mapping(r)
    rec, _ = _run(tmp_path, r, ["deps/wiremock/rig.json"])
    rig.write_text('{"to": "8086"}\n', encoding="utf-8")                   # HEAD's content, not the branch's
    assert "EVD-025" in ids(evidence.run(rec, str(r))) and evidence.run(rec, str(r)).status == "FAIL"


def test_a_restaged_switched_file_blocks(tmp_path):
    r = _repo(tmp_path)
    rig = _branch_changes_the_mapping(r)
    rec, _ = _run(tmp_path, r, ["deps/wiremock/rig.json"])
    git(r, "add", "deps/wiremock/rig.json")                                 # the switched state staged for delivery
    res = evidence.run(rec, str(r))
    assert res.status == "FAIL" and "EVD-025" in ids(res)


def test_the_switch_inside_the_recorded_command_also_passes(tmp_path):
    r = _repo(tmp_path)
    rig = r / "deps" / "wiremock" / "rig.json"
    out = tmp_path / "task" / "evidence" / "system-tests-inside.json"
    code = (f"import pathlib; p = pathlib.Path(r'{rig}'); o = p.read_text(); p.write_text('{{\"to\": \"8098\"}}'); "
            "p.write_text(o)")
    res = evidence.capture(str(r), str(out), [sys.executable, "-c", code], switched=["deps/wiremock/rig.json"])
    assert res.status == "PASS", res.to_text()
    assert evidence.run(str(out), str(r)).status == "PASS"


def test_a_secrets_allow_list_edit_keeps_run_records_current(tmp_path):
    """I115: the allow-list is read by the secrets gate when it runs; no recorded run depends on it."""
    r = _repo(tmp_path)
    (r / ".adlc").mkdir()
    allow = r / ".adlc" / "secrets-allow.txt"
    allow.write_text("# reviewed\n", encoding="utf-8")
    git(r, "add", ".adlc/secrets-allow.txt")
    rec, res = _run(tmp_path, r, name="unit.json")
    assert res.status == "PASS", res.to_text()
    allow.write_text("# reviewed\nsha256:abc  # local keystore password\n", encoding="utf-8")
    assert evidence.run(rec, str(r)).status == "PASS"
    (r / ".adlc" / "module.yaml").write_text("module: x\n", encoding="utf-8")          # other control files still count
    assert "EVD-002" in ids(evidence.run(rec, str(r)))
