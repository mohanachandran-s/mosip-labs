"""I121: batch C of HOTLIST-INTO-ADMIN needed 14 pasted approval lines, 12 of them the same TIN-005 rule for one file
each. `--rule X --target a,b,c` records them with one line; `approval batch --lines <f> --sha256 <hex>` runs a stage's
lines with one command, only if the file is the one the person was shown."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml
from test_sdlc import doc

from adlc import guard
from adlc.__main__ import main


def _task(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    root = tmp_path / "tasks"
    (root / "T1").mkdir(parents=True)
    d = doc()
    d["task_id"] = "T1"
    m = root / "T1" / "task-manifest.json"
    m.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    from adlc import manifest
    manifest.stamp_manifest(str(m))
    monkeypatch.setenv("ADLC_TASKS", str(root))
    return m


def _rules(m):
    return yaml.safe_load((m.parent / "approvals.yaml").read_text(encoding="utf-8"))["approvals"]


def _sha(f):
    return hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def test_one_rule_line_covers_several_targets(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    assert main(["approval", "add", "--id", "T1", "--rule", "TIN-005", "--target", "a/ATest.java, b/BTest.java,c/CTest.java",
                 "--approver", "Mohanachandran S", "--reason", "moved, JUnit5 only"]) == 0
    assert [(r["rule_id"], r["target"]) for r in _rules(m)] == [
        ("TIN-005", "a/ATest.java"), ("TIN-005", "b/BTest.java"), ("TIN-005", "c/CTest.java")]
    assert main(["approval", "add", "--id", "T1", "--rule", "TIN-005", "--target", "a/ATest.java,d/DTest.java",
                 "--approver", "software-developer", "--reason", "x"]) != 0          # an agent is still refused
    assert len(_rules(m)) == 3


def test_a_batch_runs_the_lines_it_was_shown(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    f = tmp_path / "batch-C.txt"
    f.write_text("# batch C\n"
                 "/d/x/adlc/bin/adlc approval add --id T1 --rule TIN-005 --target a/ATest.java,b/BTest.java "
                 "--approver \"Mohanachandran S\" --reason \"moved, JUnit5 only\"\n\n"
                 "adlc approval add --id T1 --for scope_change --scope \"golden/x.json\" "
                 "--approver \"Mohanachandran S\" --reason \"one key re-recorded\"\n", encoding="utf-8")
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f)[:12]]) == 0
    assert len(_rules(m)) == 2
    assert [a["action"] for a in json.loads(m.read_text(encoding="utf-8"))["approvals"]] == ["scope_change"]


def test_a_changed_or_foreign_batch_does_not_run(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    f = tmp_path / "b.txt"
    line = "adlc approval add --id T1 --for design --scope d --approver M --reason r\n"
    f.write_text(line, encoding="utf-8")
    shown = _sha(f)[:12]
    f.write_text(line + "adlc approval add --id T1 --for commit_pr --scope c --approver M --reason r\n",
                 encoding="utf-8")
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", shown]) != 0   # changed after shown
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", "abc"]) != 0    # too short
    for bad in ["adlc approval add --id T2 --for design --scope d --approver M --reason r",       # another task
                "adlc decision add --id T1 --approver M --reason r",                              # not an approval
                "adlc approval add --id T1 --for design --scope d --approver M --reason r; rm -rf x",
                "adlc approval add --id T1 --manifest /x --for design --scope d --approver M --reason r"]:
        f.write_text(bad + "\n", encoding="utf-8")
        assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f)]) != 0, bad
    assert not json.loads(m.read_text(encoding="utf-8"))["approvals"]


def test_a_failing_line_stops_and_from_resumes(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    f = tmp_path / "b.txt"
    f.write_text("adlc approval add --id T1 --for design --scope d --approver M --reason r\n"
                 "adlc approval add --id T1 --for design --scope d --approver M\n"
                 "adlc approval add --id T1 --for base_branch --scope b --approver M --reason r\n", encoding="utf-8")
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f)]) != 0
    assert [a["action"] for a in json.loads(m.read_text(encoding="utf-8"))["approvals"]] == ["design"]
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f), "--from", "3"]) == 0
    assert [a["action"] for a in json.loads(m.read_text(encoding="utf-8"))["approvals"]] == ["design", "base_branch"]


def test_a_subagent_cannot_run_a_batch_and_the_guard_asks_the_person(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    f = tmp_path / "b.txt"
    f.write_text("adlc approval add --id T1 --for design --scope d --approver M --reason r\n", encoding="utf-8")
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f)]) != 0
    assert not json.loads(m.read_text(encoding="utf-8"))["approvals"]
    assert guard.person_decision(f"adlc approval batch --id T1 --lines {f} --sha256 x") == "approval batch"
    assert guard.person_decision("adlc approval remove --id T1 --for x --approver M --reason r") == "approval remove"


def test_a_batch_can_close_a_review_round(tmp_path, monkeypatch):
    """I154: closing the round is the plan stage's person decision too, so it goes in the same batch."""
    m = _task(tmp_path, monkeypatch)
    assert main(["round", "add", "--id", "T1", "--comment", "C1", "--summary", "rename x", "--class", "local",
                 "--source", "reviewer"]) == 0
    assert main(["round", "agree", "--id", "T1", "--comment", "C1", "--fix", "rename x to y", "--why", "clearer"]) == 0
    f = tmp_path / "round.txt"
    f.write_text("adlc round close --id T1 --approver \"Mohanachandran S\" --reason \"all comments given\"\n"
                 "adlc approval add --id T1 --for scope_change --scope \"golden/x.json\" "
                 "--approver \"Mohanachandran S\" --reason \"one key\"\n", encoding="utf-8")
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f)[:12]]) == 0
    d = json.loads(m.read_text(encoding="utf-8"))
    assert d["review_round"]["intake_closed_by"] == "Mohanachandran S"
    f.write_text("adlc round add --id T1 --comment C9 --summary x --class local --source y\n", encoding="utf-8")
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", _sha(f)[:12]]) != 0   # not a decision
