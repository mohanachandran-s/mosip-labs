"""B222-B224, I176, I177 from REVIEW-ROUND-2."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from test_sdlc import doc, write

from adlc import budget_plan, guard, records
from adlc.__main__ import main


def test_a_guard_check_of_a_line_is_not_a_decision():                                       # B224
    assert guard.person_decision("adlc guard --shell 'adlc approval add --id R --for test_change'") == ""
    assert guard.person_decision("adlc guard --shell 'x' && adlc approval add --id R --approver a") == "approval add"


def test_a_scope_change_grants_its_target_and_refuses_prose(tmp_path):                    # B223
    m = write(tmp_path, doc())
    assert records.approval_add(m, "scope_change", "Mohanachandran S", "why",
                                "Javadoc only at line 80: drop the name").status == "FAIL"
    assert main(["approval", "add", "--manifest", m, "--for", "scope_change", "--target", "a/B.java",
                 "--approver", "Mohanachandran S", "--reason", "Javadoc", "--scope", "Javadoc only"]) == 0
    rec = [a for a in json.loads(Path(m).read_text(encoding="utf-8"))["approvals"] if a["action"] == "scope_change"][0]
    assert rec["scope"] == "a/B.java" and rec.get("note") == "Javadoc only"
    from adlc.change_scope import scope_grants
    assert ("Mohanachandran S", "a/B.java") in scope_grants(json.loads(Path(m).read_text(encoding="utf-8")))


def test_budget_set_takes_the_underscore_spelling(tmp_path):                               # I176
    m = write(tmp_path, doc())
    assert main(["budget", "set", "--manifest", m, "--per_subagent", "3.5M", "--approver", "Mohanachandran S",
                 "--reason", "let batch C finish"]) == 0
    assert json.loads(Path(m).read_text(encoding="utf-8"))["usage"]["budget"]["per_subagent"] == 3_500_000


def _repo(tmp_path):
    r = tmp_path / "repo"
    (r / "src/test/java").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    t = r / "src/test/java/GateTest.java"
    t.write_text("class GateTest {\n  // old words\n  void a() { int x = 1; }\n}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(r), "add", "."], check=True)
    subprocess.run(["git", "-C", str(r), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "x"], check=True)
    return r, t


def test_a_script_edit_of_an_existing_test_needs_a_test_change(tmp_path):                  # B222
    r, t = _repo(tmp_path)
    d = doc(task_type="review-round")
    rel = "src/test/java/GateTest.java"
    t.write_text("class GateTest {\n  // new words\n  void a() { int x = 1; }\n}\n", encoding="utf-8")
    assert guard.unapproved_test_edit(d, rel, str(r)) == ""                                 # comments only
    t.write_text("class GateTest {\n  void a() { int x = 2; }\n}\n", encoding="utf-8")
    assert "no test_change names it" in guard.unapproved_test_edit(d, rel, str(r))
    d["approvals"] = [{"action": "test_change", "scope": rel, "approver": "Mohanachandran S", "reason": "r"}]
    assert guard.unapproved_test_edit(d, rel, str(r)) == ""
    assert guard.unapproved_test_edit(doc(task_type="feature"), rel, str(r)) == ""          # not a frozen task type
    d["approvals"][0]["scope"] = "src/test/java/OldName.java"                                # a rename keeps its approval
    assert guard.unapproved_test_edit(d, rel, str(r), "src/test/java/OldName.java") == ""


def test_per_subagent_is_sized_from_developer_runs(tmp_path):                               # I177
    tasks = tmp_path / "tasks"
    for n, runs in (("A", [2_400_000, 1_200_000]), ("B", [3_000_000, 900_000])):
        (tasks / n).mkdir(parents=True)
        agents = {f"agent-{i}": {"budgeted": v, "agent_type": "adlc:development:software-developer"}
                  for i, v in enumerate(runs)}
        agents["agent-r"] = {"budgeted": 100_000, "agent_type": "adlc:review:code-reviewer"}
        (tasks / n / "usage.json").write_text(json.dumps({"by_agent": agents}), encoding="utf-8")
    runs = budget_plan.agent_runs(tasks, tasks / "C", ["A", "B"])
    assert sorted(runs) == [900_000, 1_200_000, 2_400_000, 3_000_000]                         # the reviewer left out
