"""I118: the person sets a task's usage limits with `adlc budget set`, and `task worktree --base` records an in-place
task's base. HOTLIST-INTO-ADMIN had neither, so the agent wrote Python scripts that edited task-manifest.json and the
person ran them, around the manifest checksum (MAN-023)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from test_sdlc import doc, write

from adlc import manifest, records, task, usage
from adlc.result import Result


def _read(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))


def test_the_person_sets_limits_with_a_reason_and_the_checksum_stays_valid(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    res = records.budget_set(m, {"per_subagent": 2_500_000, "packet_max_chars": 30_000, "context_warn": None},
                             "Mohanachandran S", "approved DESIGN rev 3 is 24k chars")
    assert res.status == "PASS", res.findings
    d = _read(m)
    assert d["usage"]["budget"] == {"per_subagent": 2_500_000, "packet_max_chars": 30_000}
    assert [(c["key"], c["from"], c["to"], c["by"]) for c in d["usage"]["budget_changes"]] == [
        ("packet_max_chars", None, 30_000, "Mohanachandran S"), ("per_subagent", None, 2_500_000, "Mohanachandran S")]
    assert usage.load_budget(d)["packet_max_chars"] == 30_000 and usage.load_budget(d)["per_subagent"] == 2_500_000
    assert not manifest.manifest_tampered(m)
    records.budget_set(m, {"per_subagent": 1_000_000}, "Mohanachandran S", "back down")
    assert _read(m)["usage"]["budget_changes"][-1]["from"] == 2_500_000


def test_an_agent_a_subagent_or_a_missing_reason_cannot_set_a_limit(tmp_path, monkeypatch):
    m = write(tmp_path, doc())
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    assert records.budget_set(m, {"per_subagent": 9}, "orchestrator", "more room").status == "FAIL"
    assert records.budget_set(m, {"per_subagent": 9}, "Mohanachandran S", "").status == "FAIL"
    assert records.budget_set(m, {}, "Mohanachandran S", "why").status == "FAIL"
    assert records.budget_set(m, {"per_task": 9}, "Mohanachandran S", "why").status == "FAIL"   # an exception, as before
    assert records.budget_set(m, {"per_subagent": 0}, "Mohanachandran S", "why").status == "FAIL"
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    res = records.budget_set(m, {"per_subagent": 9}, "Mohanachandran S", "more room")
    assert res.status == "FAIL" and any(f.rule_id == "APR-003" for f in res.findings)
    assert "budget" not in (_read(m).get("usage") or {})


def test_the_cli_reads_suffixes(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    from adlc.__main__ import main
    code = main(["budget", "set", "--manifest", m, "--per-subagent", "1.5M", "--packet-max-chars", "30k",
                 "--approver", "Mohanachandran S", "--reason", "big approved packet"])
    assert code == 0
    assert _read(m)["usage"]["budget"] == {"per_subagent": 1_500_000, "packet_max_chars": 30_000}


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _in_place_task(tmp_path, monkeypatch, approvals):
    clone = tmp_path / "clone"
    clone.mkdir(parents=True)
    _git(clone, "init", "-q", "-b", "consolidate")
    _git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base")
    tasks = tmp_path / "tasks"
    (tasks / "T1").mkdir(parents=True)
    d = doc()
    d["task_id"] = "T1"
    d["scope"]["repositories"] = [{"name": "admin-services", "path": clone.as_posix()}]
    d["workspace"] = {"clone": clone.as_posix()}
    stamp = "2026-12-15T00:00:00Z"
    d["approvals"] = [{"action": a, "approver": "Mohanachandran S", "reason": "r", "scope": "s", "timestamp": stamp}
                      for a in approvals]
    m = tasks / "T1" / "task-manifest.json"
    m.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    manifest.stamp_manifest(str(m))
    monkeypatch.setenv("ADLC_TASKS", str(tasks))
    return clone, m


def test_in_place_worktree_records_the_base_and_keeps_the_checksum(tmp_path, monkeypatch):
    clone, m = _in_place_task(tmp_path, monkeypatch, ["worktree_exception", "base_branch"])
    res = task._worktree("T1", "HEAD", None, Result("task"))
    assert res.status == "PASS", res.findings
    d = _read(m)
    repo = d["scope"]["repositories"][0]
    assert d["workspace"]["checkout_mode"] == "in_place"
    assert repo["branch"] == "consolidate" and repo["base_ref"] == "HEAD"
    assert repo["baseline_commit"] == _git(clone, "rev-parse", "HEAD")
    assert not manifest.manifest_tampered(str(m))
    assert not [f for f in manifest.check(str(m)).findings if f.rule_id == "MAN-023"]


def test_in_place_base_still_needs_the_persons_base_branch_and_the_checked_out_branch(tmp_path, monkeypatch):
    _, m = _in_place_task(tmp_path, monkeypatch, ["worktree_exception"])
    assert task._worktree("T1", "HEAD", None, Result("task")).status == "FAIL"           # no base_branch approval
    _, m = _in_place_task(tmp_path / "b", monkeypatch, ["worktree_exception", "base_branch"])
    assert task._worktree("T1", "HEAD", "other", Result("task")).status == "FAIL"        # not the checked-out branch
    assert task._worktree("T1", "no-such-ref", None, Result("task")).status == "FAIL"
    assert "baseline_commit" not in _read(m)["scope"]["repositories"][0]


def test_the_guard_asks_the_person_before_an_agent_runs_budget_set():
    from adlc import guard
    assert guard.person_decision("adlc budget set --id T1 --per-subagent 2M --approver M --reason r") == "budget set"
    assert guard.person_decision("bash -c 'adlc budget set --id T1 --context-warn 300k'") == "budget set"
