"""DCO on a large PR (admin-services#1398): the gate reads the commits that are pushed, GitHub's own reason is read once,
and a refresh does not re-check what has not changed."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_sdlc import HUMAN, doc, ids, write

from adlc import __main__ as cli
from adlc import branch, dco, freshness, gates, hook, manifest, pr_record
from adlc.guard import check_shell

ME, OTHER = ("Me", "me@example.org"), ("Other", "other@example.org")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, msg: str, who=ME, sign: bool = True) -> str:
    (repo / "f.txt").write_text(msg + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", f"user.name={who[0]}", "-c", f"user.email={who[1]}", "commit", "-q", *(["-s"] if sign else []), "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture(scope="module")
def _pr_once(tmp_path_factory):
    """upstream/develop <- 12 imported unsigned commits, one of mine unsigned <- task base <- a signed task commit."""
    repo = tmp_path_factory.mktemp("pr") / "svc"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", ME[0])
    _git(repo, "config", "user.email", ME[1])
    tip = _commit(repo, "root")
    _git(repo, "update-ref", "refs/remotes/upstream/develop", tip)
    for i in range(12):
        _commit(repo, f"old {i}", OTHER, sign=False)
    base = _commit(repo, "mine, unsigned", sign=False)
    _commit(repo, "MOSIP-1: the task")
    return repo, tip, base


@pytest.fixture
def pr(_pr_once, tmp_path):
    repo, tip, base = _pr_once
    return Path(shutil.copytree(repo, tmp_path / "svc")), tip, base


def _task(tmp_path, repo, base, state="COMMIT_PR", **over):
    d = doc(current_state=state, **over)
    d["scope"].update(base_commit=base, repositories=[{"name": "svc", "path": str(repo), "role": "primary",
                                                       "baseline_commit": base, "base_branch": "develop"}])
    folder = tmp_path / "task"
    folder.mkdir(exist_ok=True)
    return write(folder, d)


def _load(m) -> dict:
    return json.loads(Path(m).read_text(encoding="utf-8"))


def _stamp(m, gate) -> dict:
    return next((g for g in _load(m)["gates"] if g["gate"] == gate), {})


# --- adlc dco ----------------------------------------------------------------------------------------------------------
def test_many_findings_are_reported_once_per_rule_by_author(pr):
    repo, tip, base = pr
    res = dco.run(str(repo), f"{tip}..HEAD")
    assert res.status == "FAIL" and len(res.findings) == 1
    assert "13 commits" in res.findings[0].message and "Other 12, Me 1" in res.findings[0].message


def test_the_gate_judges_the_task_and_warns_about_the_rest_of_the_pr(pr):
    repo, _, base = pr
    res = dco.for_repo(str(repo), base, "upstream/develop")
    assert res.status == "PASS" and "1 warning" in res.summary
    msg = next(f.message for f in res.findings if f.rule_id == "DCO-004")
    assert "13 of them" in msg and "Other 12" in msg and f"Yours: {base[:10]}." in msg


def test_cli_reads_the_range_from_the_manifest_and_records_the_commit(pr, tmp_path):
    repo, _, base = pr
    m = _task(tmp_path, repo, base)
    assert cli.main(["dco", "--manifest", m]) == 0
    stamp = _stamp(m, "dco")
    assert stamp["status"] == "PASS" and stamp["checked_at_commit"] == _git(repo, "rev-parse", "HEAD")
    assert not any(f.rule_id == "MAN-021" for f in manifest.check(m).findings)


def test_a_range_that_leaves_out_task_commits_is_not_recorded(pr, tmp_path, capsys):
    repo, _, base = pr
    m = _task(tmp_path, repo, base)
    cli.main(["dco", "--manifest", m, "--range", "HEAD..HEAD"])
    assert "DCO-006" in capsys.readouterr().out and not _stamp(m, "dco")


# --- the push ----------------------------------------------------------------------------------------------------------
def test_a_pass_from_before_the_commit_does_not_let_it_be_pushed(pr, tmp_path):
    repo, _, base = pr
    m = _task(tmp_path, repo, base, approvals=[{"action": "push_and_pr", **HUMAN}])
    gates.refresh(m, "COMMIT_PR")
    assert freshness.push_stale(_load(m)) == []
    _commit(repo, "MOSIP-1: unsigned", sign=False)
    late = [f for f in manifest.transition(m, "PR_CLOSEOUT").findings if f.rule_id == "MAN-020"]
    assert len(late) == 2 and all("branch head is" in f.message for f in late)
    gates.refresh(m, "COMMIT_PR")
    assert _stamp(m, "dco")["status"] == "FAIL" and _stamp(m, "branch_scope")["status"] == "PASS"


def test_several_repositories_are_judged_on_their_own_stamps(pr, tmp_path):
    repo, _, base = pr
    m = _task(tmp_path, repo, base)
    d = _load(m)
    head = _git(repo, "rev-parse", "HEAD")
    d["scope"]["repositories"].append({"name": "two", "path": str(repo), "role": "dependency"})
    d["gates"] = [{"gate": "dco", "status": "PASS"}, {"gate": "dco:svc", "status": "PASS", "checked_at_commit": head},
                  {"gate": "dco:two", "status": "PASS", "checked_at_commit": "0" * 40}]
    assert [w.split(" ")[0] for w in freshness.push_stale(d)] == ["dco:two"]


def test_the_post_shell_hook_checks_the_new_commit(pr, tmp_path):
    repo, _, base = pr
    m = _task(tmp_path, repo, base)
    note = hook._after_commit(m, 'git commit -s -m "MOSIP-1: x"')
    assert "dco: PASS" in note and "branch_scope: PASS" in note
    assert freshness.push_stale(_load(m)) == []
    assert hook._after_commit(m, "git status") == ""
    assert hook._after_commit(_task(tmp_path, repo, base, state="IMPLEMENTATION"), "git commit -s -m x") == ""


def test_commit_and_push_in_one_command_is_refused(pr, tmp_path):
    repo, _, base = pr
    m = _task(tmp_path, repo, base)
    res = check_shell('git commit -s -m "MOSIP-1: x" && git push origin b', m)
    assert any(f.rule_id == "GRD-003" and "one command" in f.message for f in res.findings)
    alone = check_shell('git commit -s -m "MOSIP-1: then git push"', m)
    assert not any("one command" in f.message for f in alone.findings)


def test_a_pr_larger_than_githubs_dco_app_reads_is_announced(pr, monkeypatch):
    repo, _, base = pr
    assert "BR-008" not in ids(branch.run(str(repo), "upstream/develop", base, "MOSIP-1"))
    monkeypatch.setattr(branch, "PR_COMMIT_LIMIT", 10)
    res = branch.run(str(repo), "upstream/develop", base, "MOSIP-1")
    assert res.status == "PASS" and any(f.rule_id == "BR-008" and "14 commits" in f.message for f in res.findings)


# --- gates refresh -----------------------------------------------------------------------------------------------------
@pytest.fixture
def counted(pr, tmp_path, monkeypatch):
    repo, _, base = pr
    m = _task(tmp_path, repo, base)
    calls = []

    def runner(r):
        calls.append(r.path)
        return gates.Result("robustness").finish()
    monkeypatch.setitem(gates.REPO_RUNNERS, "robustness", runner)
    monkeypatch.setattr(gates, "_select", lambda ctx, s, every: ["robustness"])
    gates.refresh(m, every=True)
    assert len(calls) == 1
    return repo, m, calls


def test_an_unchanged_pass_is_kept_and_force_checks_it(counted):
    _, m, calls = counted
    res = gates.refresh(m, every=True)
    assert len(calls) == 1 and any(f.rule_id == "GAT-007" and "robustness" in f.message for f in res.findings)
    gates.refresh(m, every=True, force=True)
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["commit", "edit", "untracked", "evidence", "approval file", "manifest", "upstream"])
def test_any_changed_input_checks_again(counted, change):
    repo, m, calls = counted
    if change == "commit":
        _commit(repo, "MOSIP-1: more")
    elif change == "edit":
        (repo / "f.txt").write_text("edited\n", encoding="utf-8")
    elif change == "untracked":
        (repo / "New.java").write_text("class New {}\n", encoding="utf-8")
    elif change == "evidence":
        (Path(m).parent / "evidence" / "unit.json").write_text("{}", encoding="utf-8")
    elif change == "approval file":
        (Path(m).parent / "approvals.yaml").write_text("rules: []\n", encoding="utf-8")
    elif change == "manifest":
        d = _load(m)
        d["scope"]["approved_paths"] = ["other/**"]
        Path(m).write_text(json.dumps(d), encoding="utf-8")
    else:
        _git(repo, "update-ref", "refs/remotes/upstream/develop", "HEAD")
    gates.refresh(m, every=True)
    assert len(calls) == 2


def test_a_failed_gate_is_always_checked_again(counted, monkeypatch):
    _, m, calls = counted
    d = _load(m)
    d["gates"][0]["status"] = "FAIL"
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    gates.refresh(m, every=True)
    assert len(calls) == 2


# --- adlc pr record ----------------------------------------------------------------------------------------------------
UNREADABLE = ("The DCO check could not be evaluated because the complete pull request commit list could not be retrieved. "
              "That fallback did not complete, so the DCO verdict is unknown.")


def _view(required, dco_summary=UNREADABLE, **state):
    checks = {"build": "SUCCESS", "DCO": "FAILURE", **state}
    return {"url": "https://github.com/o/r/pull/7", "title": "MOSIP-1: x", "headRefOid": "a" * 40, "unresolved_threads": 0,
            "required_checks": required, "dco": {"summary": dco_summary, "commits": 1538},
            "statusCheckRollup": [{"__typename": "CheckRun", "name": n, "status": "COMPLETED", "conclusion": c}
                                  for n, c in checks.items()]}


def _record(tmp_path, view, m=None):
    m = m or write(tmp_path, doc(current_state="PR_CLOSEOUT"))
    return m, pr_record.record(m, view["url"], view=view)


def test_an_unreadable_pr_is_told_apart_and_remembered(tmp_path):
    m, res = _record(tmp_path, _view(["build"]))
    first = next(f.message for f in res.findings if f.rule_id == "PRR-004")
    assert "1538 commits" in first and "maintainer" in first and "same as on the last read" not in first
    assert _load(m)["pr"]["dco"]["verdict"] == "unknown"
    _, again = _record(tmp_path, _view(["build"]), m)
    assert any(f.rule_id == "PRR-004" and "same as on the last read" in f.message for f in again.findings)
    _, fixed = _record(tmp_path, _view(["build"], DCO="SUCCESS"), m)
    assert "PRR-004" not in ids(fixed) and "dco" not in _load(m)["pr"]


def test_a_missing_sign_off_is_named_as_one(tmp_path):
    _, res = _record(tmp_path, _view(["build"], "Commit sha: 60c9c46, Author: Me; The sign-off is missing."))
    assert "PRR-005" in ids(res) and "PRR-004" not in ids(res)


def test_only_required_checks_decide_and_an_optional_failure_can_be_triaged(tmp_path):
    m, res = _record(tmp_path, _view(["build"]))
    got = _load(m)["pr"]
    assert got["ci_status"] == "PASS" and got["ci_optional_failed"] == ["DCO"] and "PRR-006" in ids(res)
    assert not any("ci_status" in f.message for f in manifest.transition(m, "FAILURE_TRIAGE").findings)
    m, _ = _record(tmp_path, _view(["build", "DCO"]))
    assert _load(m)["pr"]["ci_status"] == "FAIL"


@pytest.mark.parametrize("required", [None, []])
def test_every_check_decides_when_the_required_ones_are_unknown_or_none(tmp_path, required):
    m, _ = _record(tmp_path, _view(required))
    assert _load(m)["pr"]["ci_status"] == "FAIL"


def test_a_required_check_that_never_reported_is_named(tmp_path):
    _, res = _record(tmp_path, _view(["build", "kernel-syncdata-service / build-dockers"]))
    assert any(f.rule_id == "PRR-007" and "kernel-syncdata-service" in f.message for f in res.findings)


def test_required_checks_come_from_protection_and_rulesets(monkeypatch):
    def gh(args):
        if "rules/branches" in args[1]:
            return json.dumps([{"type": "required_status_checks",
                                "parameters": {"required_status_checks": [{"context": "lint"}]}}])
        return json.dumps({"protection": {"required_status_checks": {"contexts": ["build"]}}})
    monkeypatch.setattr(pr_record, "_gh", gh)
    assert pr_record.required_checks("o/r", "release/1.2") == ["build", "lint"]

    def refused(args):
        raise RuntimeError("HTTP 403")
    monkeypatch.setattr(pr_record, "_gh", refused)
    assert pr_record.required_checks("o/r", "develop") is None
