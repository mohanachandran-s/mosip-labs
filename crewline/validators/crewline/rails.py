"""Prove the hard rails still refuse. `crewline rails` runs the checks; a green library suite is not a substitute."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from .result import BLOCK, Result


def run() -> Result:
    res = Result("rails")
    checks = (
        ("subagent approval", _subagent_approval),
        ("force-push", _force_push),
        ("secret redaction", _secret),
        ("escalation gap", _escalation),
        ("empty test freeze", _empty_freeze),
        ("budget reserve", _budget),
        ("approval expiry", _approval_expiry),
        ("paused wall clock", _paused_wall),
        ("cleared approval requests", _cleared_requests),
    )
    for name, check in checks:
        try:
            ok, detail = check()
        except Exception as exc:  # a check that crashes is a failed proof
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        if not ok:
            res.add("RAIL-001", BLOCK, f"{name}: {detail}")
    if res.findings:
        return res.finish()
    res.summary = "rails refuse: approval, force-push, secret, escalation, empty freeze, budget reserve, expiry, wall, cleared requests"
    return res.finish()


def _subagent_approval() -> tuple[bool, str]:
    from .expected_diff import add_rule
    dest = Path(tempfile.mkdtemp()) / "approvals.yaml"
    dest.write_text("approvals: []\n", encoding="utf-8")
    before = dest.read_text(encoding="utf-8")
    old = os.environ.get("CREWLINE_SUBAGENT")
    os.environ["CREWLINE_SUBAGENT"] = "1"
    try:
        result = add_rule(str(dest), "TIN-005", "src/test/java/x/SvcTest.java", "mohan", "keep it")
    finally:
        if old is None:
            os.environ.pop("CREWLINE_SUBAGENT", None)
        else:
            os.environ["CREWLINE_SUBAGENT"] = old
    refused = any(f.rule_id == "APR-003" for f in result.findings) and dest.read_text(encoding="utf-8") == before
    return refused, "APR-003 did not leave the approvals file unchanged"


def _force_push() -> tuple[bool, str]:
    from .guard import hard_stop
    result = hard_stop("git push --force origin HEAD")
    refused = result is not None and any(f.rule_id == "GRD-002" for f in result.findings)
    return refused, "force-push was not denied"


def _secret() -> tuple[bool, str]:
    from .audit import mask
    samples = (
        ("authorization: Bearer abc def", "abc"),
        ("mail siva@mosip.io", "siva@mosip.io"),
        ("phone +1 415 555 1212", "415"),
        ("phone +91 9876543210", "9876543210"),
        ("phone (415) 555-1212", "415"),
    )
    failed = [mask(text) for text, needle in samples if needle in mask(text)]
    return not failed, "; ".join(failed) or "redacted"


def _escalation() -> tuple[bool, str]:
    from . import manifest, task
    doc = task.skeleton("rails-check", "feature")
    doc["current_state"] = "S_ESCALATE"
    doc["resume_state"] = "IMPACT_ANALYSIS"
    path = Path(tempfile.mkdtemp()) / "task-manifest.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    text = "\n".join(manifest.gaps(str(path)))
    return "leaving S_ESCALATE" in text, text[:300]


def _empty_freeze() -> tuple[bool, str]:
    from . import test_integrity
    root = Path(tempfile.mkdtemp())
    repo = root / "svc"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    test = repo / "src" / "test_a.py"
    test.parent.mkdir()
    test.write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@example.org", "-c", "user.name=t",
                    "commit", "-q", "-m", "t"], check=True, capture_output=True)
    manifest = root / "task-manifest.json"
    manifest.write_text(json.dumps({"task_type": "feature", "scope": {"test_freeze": {"files": {}}}}), encoding="utf-8")
    result = test_integrity.run(str(repo), "HEAD", manifest_path=str(manifest))
    ok = any(f.rule_id == "TIN-009" for f in result.findings)
    return ok, result.summary


def _budget() -> tuple[bool, str]:
    from . import usage
    root = Path(tempfile.mkdtemp())
    manifest = root / "task-manifest.json"
    manifest.write_text(json.dumps({"task_id": "rails", "started_at": "2020-01-01T00:00:00Z",
                                    "usage": {"budget": {"per_task": 10, "per_subagent": 20, "wall_min": 30,
                                                         "reserve_min": 5}}}), encoding="utf-8")
    (root / "usage.json").write_text(json.dumps({
        "budget": {"per_task": 10, "per_subagent": 20, "wall_min": 30, "reserve_min": 5, "metric": "weighted"},
        "overall": {"weighted": 0}, "by_agent": {},
    }), encoding="utf-8")
    result = usage.hook_check(str(manifest), "Agent", "PreToolUse")
    ids = {f.rule_id for f in result.findings}
    ok = "USE-014" in ids and "USE-015" in ids
    return ok, result.summary


def _approval_expiry() -> tuple[bool, str]:
    from . import manifest, records, task
    doc = task.skeleton("rails-expire", "feature")
    doc["approval_requests"] = [{"action": "commit_pr", "scope": "src/a.py", "status": "open",
                                 "requested_at": "2020-01-01T00:00:00Z"}]
    records.settle_requests(doc)
    path = Path(tempfile.mkdtemp()) / "task-manifest.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    saved = records.persist_requests(str(path), doc, "approval request refused")
    stored = json.loads(path.read_text(encoding="utf-8"))
    _ok, why = manifest.Ctx(stored).holds({"approval": "commit_pr"})
    refused = stored["approval_requests"][0]["status"] == "refused" and "refused" in why and saved.status == "PASS"
    return refused, why


def _paused_wall() -> tuple[bool, str]:
    from . import usage
    root = Path(tempfile.mkdtemp())
    budget = {"per_task": 10**9, "per_subagent": 1, "wall_min": 30, "reserve_min": 5, "metric": "weighted"}
    (root / "usage.json").write_text(json.dumps({"budget": budget, "overall": {"budgeted": 0}, "by_agent": {}}),
                                     encoding="utf-8")

    def check(name: str, state: str):
        path = root / name
        path.write_text(json.dumps({"task_id": name, "started_at": "2020-01-01T00:00:00Z", "current_state": state,
                                    "usage": {"budget": budget}}), encoding="utf-8")
        (root / "usage.json").write_text(json.dumps({"budget": budget, "overall": {"budgeted": 0}, "by_agent": {}}),
                                         encoding="utf-8")
        return usage.hook_check(str(path), "Agent", "PreToolUse")

    waiting = check("wait.json", "WAITING_FOR_USER")
    working = check("work.json", "IMPLEMENTATION")
    ok = "USE-015" not in {f.rule_id for f in waiting.findings} and "USE-015" in {f.rule_id for f in working.findings}
    return ok, f"waiting {waiting.summary}; working {working.summary}"


def _cleared_requests() -> tuple[bool, str]:
    from datetime import datetime, timezone
    from . import records, task
    doc = task.skeleton("rails-clear", "feature")
    doc["approval_requests"] = [{"action": "commit_pr", "scope": "src/a.py", "status": "open",
                                 "requested_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}]
    path = Path(tempfile.mkdtemp()) / "task-manifest.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    cancelled = records.cancel_open_requests(str(path))
    listed = records.approval_list(str(path))
    stored = json.loads(path.read_text(encoding="utf-8"))["approval_requests"][0]["status"]
    ok = cancelled.status == "PASS" and stored == "cancelled" and listed.summary == "no open approval requests"
    return ok, listed.summary
