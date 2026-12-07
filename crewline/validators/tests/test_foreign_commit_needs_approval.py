"""B145: with a manifest, a foreign commit counts only when a person's foreign_commit approval names it; the same
approval lets `gates refresh` pass branch_scope."""
from __future__ import annotations

from test_sdlc import commit_all, doc, git, write

from crewline import branch, records


def test_approved_commits_reads_complete_approvals(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    assert branch.approved_commits(m) == []
    res = records.approval_add(m, "foreign_commit", "Mohan", "T3 fixes ride in this PR", "37cb5b125f")
    assert res.status == "PASS", res.to_text()
    assert branch.approved_commits(m) == ["37cb5b125f"]


def test_foreign_commit_remediation_names_the_approval(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    commit_all(repo, "MOSIP-1 base")
    import subprocess
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "branch", "up"], check=True)
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    commit_all(repo, "OTHER-9 not ours")
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    res = branch.run(str(repo), "up", base, ["MOSIP-1"])
    f = next(x for x in res.findings if x.rule_id == "BR-002")
    assert "approval add --for foreign_commit" in f.remediation
    assert not any(x.rule_id == "BR-002" for x in branch.run(str(repo), "up", base, ["MOSIP-1"], [sha[:10]]).findings)


def test_base_not_on_upstream_warns_with_the_commits_below(tmp_path):
    """B147: a base that is a local commit (not on the upstream branch) means the PR carries more than the task."""
    import subprocess
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    commit_all(repo, "upstream root")
    subprocess.run(["git", "-C", str(repo), "branch", "up"], check=True)
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    commit_all(repo, "OTHER-1 earlier local work")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / "c.txt").write_text("c\n", encoding="utf-8")
    commit_all(repo, "MOSIP-1 the task")
    res = branch.run(str(repo), "up", base, ["MOSIP-1"])
    f = next(x for x in res.findings if x.rule_id == "BR-007")
    assert f.severity == "WARN" and "OTHER-1 earlier local work" in f.message
    assert not any(x.rule_id == "BR-004" for x in res.findings)
    on = branch.run(str(repo), "up", subprocess.run(["git", "-C", str(repo), "rev-parse", "up"], capture_output=True,
                                                     text=True).stdout.strip(), ["MOSIP-1", "OTHER-1"])
    assert not any(x.rule_id == "BR-007" for x in on.findings)
