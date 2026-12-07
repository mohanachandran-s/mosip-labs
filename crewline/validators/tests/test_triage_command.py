"""B125: `crewline triage` sets repair.classification; entering the repair loop counts the attempt."""
import json

from crewline import manifest, records
from test_sdlc import READY, doc, ids, write  # noqa: F401


def _triaged(tmp_path, **over):
    d = doc(current_state="FAILURE_TRIAGE", gates=READY, **over)
    path = write(tmp_path, d)
    (tmp_path / "evidence").mkdir()
    rec = {"command": "./run-local.sh init", "cwd": str(tmp_path), "exit_code": 1, "started_at": "2026-12-07T05:30:00Z",
           "commit": "abc", "worktree_digest": "d", "log": "x.log"}
    (tmp_path / "evidence" / "system-tests.json").write_text(json.dumps(rec), encoding="utf-8")
    return path


def test_triage_unblocks_the_repair_loop_and_counts_the_attempt(tmp_path):
    path = _triaged(tmp_path)
    blocked = manifest.transition(path, "IMPLEMENTATION")
    assert "TRN-002" in ids(blocked)
    assert any("crewline triage" in (f.remediation or "") for f in blocked.findings)
    rec = records.triage_record(path, "CODE_UNDER_CHANGE", "run-local.sh lacks the surefire 3.5 flag",
                                ["evidence/system-tests.json"], "run-local|surefire|BUILD FAILURE")
    assert rec.status == "PASS"
    assert manifest.apply(path, "IMPLEMENTATION", note="fix").status == "PASS"
    rep = json.loads(open(path, encoding="utf-8").read())["repair"]
    assert rep["dev_attempt_count"] == 1 and rep["attempt_count"] == 0
    assert rep["attempt_history"][-1]["track"] == "dev" and rep["attempt_history"][-1]["outcome"] == "IN_PROGRESS"
    assert rep["attempt_history"][-1]["evidence_refs"] == ["evidence/system-tests.json"]
    from crewline.result import Result
    check = Result("m")
    manifest._semantic(json.loads(open(path, encoding="utf-8").read()), check)
    assert "MAN-003" not in ids(check)                       # counters agree with the history


def test_triage_refusals(tmp_path):
    path = _triaged(tmp_path)
    assert "TRI-002" in ids(records.triage_record(path, "AUTOMATION", "", ["evidence/system-tests.json"]))
    assert "TRI-002" in ids(records.triage_record(path, "AUTOMATION", "h", ["evidence/missing.json"]))
    assert "REC-001" in ids(records.triage_record(path, "GUESS", "h", ["evidence/system-tests.json"]))
    other = tmp_path / "other"
    other.mkdir()
    p2 = write(other, doc(current_state="IMPLEMENTATION"))
    assert "TRI-001" in ids(records.triage_record(p2, "AUTOMATION", "h", ["x"]))


def test_next_triage_marks_the_attempt_still_failing(tmp_path):
    path = _triaged(tmp_path)
    records.triage_record(path, "CODE_UNDER_CHANGE", "h", ["evidence/system-tests.json"])
    assert manifest.apply(path, "IMPLEMENTATION", note="fix").status == "PASS"
    d = json.loads(open(path, encoding="utf-8").read())
    d["current_state"] = "SYSTEM_TEST_EXECUTION"       # the fixture skips the states between
    open(path, "w", encoding="utf-8").write(json.dumps(d))
    manifest.stamp_manifest(path)
    res = manifest.apply(path, "FAILURE_TRIAGE", note="still red")
    assert res.status == "PASS", [(f.rule_id, f.message) for f in res.findings]
    rep = json.loads(open(path, encoding="utf-8").read())["repair"]
    assert rep["attempt_history"][-1]["outcome"] == "STILL_FAILING" and rep["classification"] == ""
