"""B144: `git add` of a change the guard already reported does not report it again (GRD-011 / GRD-012)."""
from __future__ import annotations

from test_sdlc import commit_all, doc, git, write

from crewline import guard


def _setup(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    commit_all(repo, "base")
    m = write(tmp_path, doc(scope={"module": "m", "approved_paths": ["local/**"],
                                   "repositories": [{"name": "r", "path": str(repo)}]}))
    return repo, m


def test_staging_a_reported_change_is_quiet(tmp_path):
    repo, m = _setup(tmp_path)
    (repo / "a.txt").write_text("b\n", encoding="utf-8")                 # ` M`
    (repo / "new.txt").write_text("n\n", encoding="utf-8")               # `??`
    first = {f.path for f in guard.post_shell(m).findings if f.rule_id == "GRD-011"}
    assert first == {"a.txt", "new.txt"}
    git(repo, "add", "-A")                                                # `M `, `A `
    assert not [f for f in guard.post_shell(m).findings if f.rule_id == "GRD-011"]


def test_a_deletion_after_a_report_is_new(tmp_path):
    repo, m = _setup(tmp_path)
    (repo / "a.txt").write_text("b\n", encoding="utf-8")
    guard.post_shell(m)
    (repo / "a.txt").unlink()
    assert any(f.rule_id == "GRD-011" and f.path == "a.txt" for f in guard.post_shell(m).findings)


def test_old_seen_rows_are_read():
    assert guard._seen_key("GRD-012| M|x/y") == guard._seen_key("GRD-012|M |x/y") == "GRD-012|M|x/y"
    assert guard._seen_key("GRD-011|??|n") == "GRD-011|A|n"
