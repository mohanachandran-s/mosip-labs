"""I158: the budget is sized once, with the plan, from what comparable earlier tasks used, and approved in the same
batch as the plan. ARCH-REVIEW-FIXES stopped on a 1M per-state cap at 3.76M after its full suite had passed."""
from __future__ import annotations

import hashlib
import json

from test_approval_batch import _task

from adlc import budget_plan
from adlc.__main__ import main
from adlc.usage import load_budget


def _usage(root, name, task_type, stages, total=0):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "task-manifest.json").write_text(json.dumps({"task_type": task_type}), encoding="utf-8")
    (d / "usage.json").write_text(json.dumps({"overall": {"budgeted": total},
                                              "by_stage": {s: {"budgeted": n} for s, n in stages.items()}}),
                                  encoding="utf-8")


def _info(res):
    (f,) = [f for f in res.findings if f.rule_id in ("BUD-001", "BUD-002")]
    return f


def _set_state(m, state, task_type="feature"):
    d = json.loads(m.read_text(encoding="utf-8"))
    d.update(current_state=state, task_type=task_type)
    m.write_text(json.dumps(d), encoding="utf-8")


def test_only_comparable_tasks_size_the_budget(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    _set_state(m, "IMPLEMENTATION_PLAN")
    root = m.parent.parent
    _usage(root, "BIG", "service-consolidation", {"IMPLEMENTATION": 95_000_000})
    f = _info(budget_plan.estimate(str(m)))
    assert f.rule_id == "BUD-002" and "--like" in f.remediation         # a consolidation says nothing about a feature
    _usage(root, "F1", "feature", {"IMPLEMENTATION": 3_000_000, "QUALITY_GATE": 100_000})
    res = budget_plan.estimate(str(m))
    f = _info(res)
    assert f.rule_id == "BUD-001" and "from F1" in f.message and "BIG" not in f.message
    assert "--hot-state IMPLEMENTATION=4000000" in res.inputs["lines"][0]        # 3M x 1.25, rounded up to 0.5M
    assert "QUALITY_GATE=" not in res.inputs["lines"][0]                        # under its default cap: not raised


def test_like_and_scale_use_a_bigger_task_for_a_smaller_plan(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    _set_state(m, "IMPLEMENTATION_PLAN", "refactor")
    _usage(m.parent.parent, "SYNC", "service-consolidation", {"IMPLEMENTATION": 19_664_816})
    res = budget_plan.estimate(str(m), like=["SYNC"], scale=0.15)
    assert "x0.15" in _info(res).message and "--hot-state IMPLEMENTATION=4000000" in res.inputs["lines"][0]


def test_the_plan_batch_records_the_budget_and_the_waiver_with_one_command(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    f = tmp_path / "plan.txt"
    f.write_text('adlc approval add --id T1 --for scope_change --scope "golden/x.json" --approver "Mohanachandran S" '
                 '--reason "plan"\n'
                 'adlc budget set --id T1 --hot-state IMPLEMENTATION=4M --hot-state QUALITY_GATE=1500000 '
                 '--approver "Mohanachandran S" --reason "sized from the plan"\n'
                 'adlc tracker waive --id T1 --subtasks --approver "Mohanachandran S" --reason "the ticket alone" '
                 '--scope "subtasks"\n', encoding="utf-8")
    sha = hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", sha[:12]]) == 0
    d = json.loads(m.read_text(encoding="utf-8"))
    hot = load_budget(d)["hot_states"]
    assert hot["IMPLEMENTATION"] == 4_000_000 and hot["QUALITY_GATE"] == 1_500_000
    assert {c["key"] for c in d["usage"]["budget_changes"]} == {"hot_states.IMPLEMENTATION", "hot_states.QUALITY_GATE"}


def test_a_batch_still_refuses_other_commands_and_bad_caps(tmp_path, monkeypatch):
    m = _task(tmp_path, monkeypatch)
    for line in ('adlc decision add --id T1 --text x --approver "Mohanachandran S"\n',
                 'adlc budget set --id T2 --hot-state IMPLEMENTATION=4M --approver "Mohanachandran S" --reason r\n'):
        f = tmp_path / "b.txt"
        f.write_text(line, encoding="utf-8")
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", sha[:12]]) != 0
    assert main(["budget", "set", "--id", "T1", "--hot-state", "NOT_A_STATE=4M", "--approver", "Mohanachandran S",
                 "--reason", "r"]) != 0
    assert main(["budget", "set", "--id", "T1", "--hot-state", "IMPLEMENTATION=4M", "--approver", "software-developer",
                 "--reason", "r"]) != 0                                          # an agent never sets a budget
