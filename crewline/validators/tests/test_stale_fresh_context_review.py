"""B131: a fresh-context review of code that changed since does not carry the task on (MAN-025)."""
from __future__ import annotations

import subprocess

from crewline import manifest
from crewline.gitio import head, worktree_digest
from crewline.result import Result


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@example.test"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "a.properties").write_text("x=1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)
    return repo


def _doc(repo, **stamps):
    return {"scope": {"repositories": [{"path": str(repo)}]},
            "reviews": {"reviewed_at_commit": {k: v[0] for k, v in stamps.items()},
                        "reviewed_at_digest": {k: v[1] for k, v in stamps.items()}}}


def _man025(doc, **kw):
    res = Result("t")
    manifest._review_moved(doc, res, **kw)
    return [f for f in res.findings if f.rule_id == "MAN-025"]


def test_fresh_review_of_older_code_blocks(tmp_path):
    repo = _repo(tmp_path)
    old = (head(repo), worktree_digest(repo))
    (repo / "a.properties").write_text("x=1\nmosip.global.end-points=/login-redirect/**\n", encoding="utf-8")
    now = (head(repo), worktree_digest(repo))
    found = _man025(_doc(repo, implementation_review=now, fresh_context_review=old))
    assert len(found) == 1
    assert "fresh_context_review" in found[0].message
    assert "fresh-review" in (found[0].remediation or "")


def test_both_reviews_of_the_current_tree_pass(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.properties").write_text("x=2\n", encoding="utf-8")
    now = (head(repo), worktree_digest(repo))
    assert not _man025(_doc(repo, implementation_review=now, fresh_context_review=now))


def test_implementation_review_still_checked(tmp_path):
    repo = _repo(tmp_path)
    old = (head(repo), worktree_digest(repo))
    (repo / "a.properties").write_text("x=3\n", encoding="utf-8")
    found = _man025(_doc(repo, implementation_review=old))
    assert len(found) == 1 and "implementation_review" in found[0].message


def test_leaving_fresh_context_review_checks_the_stamps():
    src = open(manifest.__file__, encoding="utf-8").read()
    assert 'src == "FRESH_CONTEXT_REVIEW" and to_state == "SYSTEM_TEST_EXECUTION"' in src
