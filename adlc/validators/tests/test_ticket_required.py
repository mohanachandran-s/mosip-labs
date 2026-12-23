"""1.8.0: every task has an open ticket, and every commit subject starts with it."""
import json
import os
import subprocess

import pytest

from adlc import branch, guard, hook, manifest, records
from test_guard import HUMAN, ids, write_manifest


def _ticket(**over):
    return {"system": "jira", "key": "MOSIP-1", "confirmed_by": "mohan", **over}


def _intake(tmp_path, **over):
    d = {"current_state": "INPUT_VALIDATION", "adlc_version": "1.8.0", "tracker": _ticket(),
         "gates": [{"gate": "input_readiness", "status": "PASS"}], **over}
    return write_manifest(tmp_path, **d)


def _next(m):
    return next(f for f in manifest.transition(m, "IMPLEMENTATION_PLAN").findings if f.rule_id == "MAN-017").message


# --- closed tickets ---------------------------------------------------------------------------------------------------
def test_a_ticket_with_no_recorded_state_stops_a_new_task_only(tmp_path):
    assert "open or closed" in _next(_intake(tmp_path))
    old = _intake(tmp_path, adlc_version="1.7.0")
    assert "MAN-017" not in ids(manifest.transition(old, "IMPLEMENTATION_PLAN"))


def test_a_closed_ticket_needs_the_persons_yes_once(tmp_path):
    m = _intake(tmp_path)
    assert "TRK-003" in ids(records.tracker_state(m, "closed"))
    assert "is closed" in _next(m)
    assert records.tracker_state(m, "open").status == "FAIL"                       # nobody said yes
    other = records.approval_add(m, "reopen_tracker_item", "mohan", "still needed", "MOSIP-12")
    assert other.status == "PASS" and records.tracker_state(m, "open").status == "FAIL"        # a yes to another ticket
    records.approval_add(m, "reopen_tracker_item", "mohan", "still needed", "MOSIP-1")
    assert records.tracker_state(m, "open").status == "PASS"
    t = json.loads(open(m, encoding="utf-8").read())["tracker"]
    assert t["state"] == "open" and t["reopened"]["approver"] == "mohan"
    assert "MAN-017" not in ids(manifest.transition(m, "IMPLEMENTATION_PLAN"))
    records.tracker_state(m, "closed")
    assert records.tracker_state(m, "open").status == "FAIL"                       # the yes was used


def test_a_ticket_closed_by_the_merged_pr_does_not_stop_the_task(tmp_path):
    m = write_manifest(tmp_path, current_state="PR_CLOSEOUT", adlc_version="1.8.0", tracker=_ticket(state="closed"))
    assert not any("closed" in f.message for f in manifest.transition(m, "FINAL_REPORT").findings if f.rule_id == "MAN-017")


def test_github_answers_for_its_own_issue(tmp_path, monkeypatch):
    m = _intake(tmp_path, tracker={"system": "github", "key": "mosip/x#7", "confirmed_by": "mohan"})
    monkeypatch.setattr(records, "_github_state", lambda *a: "closed")
    assert records.tracker_state(m, "open").status == "FAIL"
    records.tracker_state(m)
    assert json.loads(open(m, encoding="utf-8").read())["tracker"]["state"] == "closed"


def test_relinking_does_not_reopen_and_another_ticket_starts_clean(tmp_path):
    m = _intake(tmp_path, tracker=_ticket(state="closed"))
    assert records.tracker_link(m, "MOSIP-1", "", "mohan", state="open").status == "FAIL"
    assert records.tracker_link(m, "MOSIP-2", "", "mohan", title="Another", state="open").status == "PASS"
    assert json.loads(open(m, encoding="utf-8").read())["tracker"]["key"] == "MOSIP-2"


def test_gh_issue_reopen_needs_the_approval(tmp_path):
    assert "GRD-017" in ids(guard.check_shell("gh issue reopen 7", _intake(tmp_path)))
    ok = _intake(tmp_path, approvals=[{"action": "reopen_tracker_item", **HUMAN}])
    assert guard.check_shell("gh issue reopen 7", ok).status == "PASS"


# --- the commit subject -----------------------------------------------------------------------------------------------
GOOD = ['git commit -s -m "MOSIP-1: fix"', "git commit -sm 'MOSIP-1: fix'", 'git commit -s --message="MOSIP-1: fix"',
        'cd /x && git -C /x commit -s -m "MOSIP-1: fix" -m "body"',
        "git commit -s -m \"$(cat <<'EOF'\nMOSIP-1: it's a \"fix\"\n\nbody\nEOF\n)\"",
        "git commit -s -F - <<'EOF'\nMOSIP-1: fix\n\nuse -m \"x\"\nEOF",
        "git commit -s -m @'\nMOSIP-1: fix\n'@", "git commit -s --amend --no-edit"]
BAD = ['git commit -s -m "Fix MOSIP-1"', 'git commit -s -m "MOSIP-12: fix"', 'git commit -s -m "MOSIP-1 fix"',
       "git commit -s", "git commit -s -m \"$(cat <<'EOF'\nfix\n\nMOSIP-1: no\nEOF\n)\"", 'git commit -s -m "$MSG"',
       "git commit -s -F /no/such/file", "git commit -s -F - <<'EOF'\nfix -m 'MOSIP-1: x'\nEOF"]


@pytest.mark.parametrize("command", GOOD)
def test_commit_subject_starts_with_the_key(tmp_path, command):
    assert "GRD-024" not in ids(guard.check_shell(command, write_manifest(tmp_path)))


@pytest.mark.parametrize("command", BAD)
def test_another_commit_subject_is_refused(tmp_path, command):
    assert "GRD-024" in ids(guard.check_shell(command, write_manifest(tmp_path)))


def test_commit_message_file_and_github_key(tmp_path):
    m = write_manifest(tmp_path, tracker={"system": "github", "key": "mosip/x#7", "confirmed_by": "mohan"})
    f = tmp_path / "msg.txt"
    f.write_text("#7: fix\n", encoding="utf-8")
    assert "GRD-024" not in ids(guard.check_shell(f'git commit -s -F "{f.as_posix()}"', m))
    f.write_text("fix #7\n", encoding="utf-8")
    assert "GRD-024" in ids(guard.check_shell(f'git commit -s -F "{f.as_posix()}"', m))


def test_git_hook_judges_the_message_being_committed(tmp_path):
    m, f = write_manifest(tmp_path), tmp_path / "MSG"
    for subject, bad in (("MOSIP-1: it's done", False), ("done", True)):
        f.write_text(subject + "\n\nSigned-off-by: a <a@b.example>\n", encoding="utf-8")
        assert ("GRD-024" in ids(guard.check_shell(hook._git_commit_command(str(f), final=True), m))) is bad
        assert "GRD-024" not in ids(guard.check_shell(hook._git_commit_command(str(f)), m))    # pre-commit: old message


def test_branch_check_wants_the_prefix(tmp_path):
    def git(*a):
        env = {**os.environ, "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b.example", "GIT_COMMITTER_NAME": "a",
               "GIT_COMMITTER_EMAIL": "a@b.example"}
        return subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True, text=True, env=env).stdout.strip()
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    git("branch", "up")
    base = git("rev-parse", "HEAD")
    git("commit", "-q", "--allow-empty", "-m", "MOSIP-1: good")
    assert branch.run(str(tmp_path), "up", base, "MOSIP-1").status == "PASS"
    git("commit", "-q", "--allow-empty", "-m", "Fix MOSIP-1")
    res = branch.run(str(tmp_path), "up", base, "MOSIP-1")
    assert res.status == "FAIL" and "BR-009" in ids(res) and "BR-002" not in ids(res)
    assert branch.run(str(tmp_path), "up", base, "MOSIP-1", prefix=False).status == "PASS"       # an older task only warns
