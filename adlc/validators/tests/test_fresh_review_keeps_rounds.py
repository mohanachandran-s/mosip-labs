"""B138: a second `adlc fresh-review` keeps the first round's packet under packets/history/."""
from __future__ import annotations

from pathlib import Path

from test_sdlc import doc, write

from adlc import packets


def test_second_round_keeps_the_first(tmp_path):
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    dest = packets.packet_path(m, "FRESH_CONTEXT_REVIEW")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("# Fresh context review\n\nF-1..F-5 and the reviewer's notes\n", encoding="utf-8")
    res = packets.build_fresh(m)
    assert res.status == "PASS"
    kept = list((dest.parent / "history").glob("FRESH_CONTEXT_REVIEW-*.md"))
    assert len(kept) == 1 and "F-1..F-5" in kept[0].read_text(encoding="utf-8")
    assert "F-1..F-5" not in dest.read_text(encoding="utf-8")          # the new reviewer's packet starts clean
    assert any("previous round is kept" in f.message for f in res.findings)


def test_unchanged_packet_is_not_copied(tmp_path):
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    packets.build_fresh(m)
    packets.build_fresh(m)
    dest = packets.packet_path(m, "FRESH_CONTEXT_REVIEW")
    assert not (dest.parent / "history").exists()


def _merge_repo(tmp_path, files):
    """B184: a base commit, then `files` new files spread over a few folders, like a service merge."""
    from test_sdlc import commit_all, git
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    base = commit_all(repo, "base")
    for i in range(files):
        f = repo / "admin" / f"module{i % 7}" / "src" / f"SomeRatherLongClassNameNumber{i:04d}.java"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"class C{i} {{}}\n", encoding="utf-8")
    commit_all(repo, "merge")
    return repo, base


def test_small_diff_stat_stays_whole(tmp_path):
    repo, base = _merge_repo(tmp_path, 3)
    out = packets._diff_stat(str(repo), base, 10000)
    assert "SomeRatherLongClassNameNumber0002.java" in out and "summarised" not in out


def test_oversized_diff_stat_is_summarised_per_folder_and_fits(tmp_path):
    repo, base = _merge_repo(tmp_path, 400)
    out = packets._diff_stat(str(repo), base, 2000)
    assert len(out) <= 2000
    assert "summarised per folder" in out and "400 files changed" in out
    assert "admin/module0/src/" in out and f"diff --stat {base}" in out
    assert "SomeRatherLongClassNameNumber" not in out          # no per-file rows


def test_fresh_packet_of_a_large_merge_is_under_the_packet_cap(tmp_path):
    repo, base = _merge_repo(tmp_path, 1500)
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    d = doc()
    d["scope"]["repositories"] = [{"path": str(repo)}]
    d["scope"]["base_commit"] = base
    m = write(tmp_path / "tasks" / "T", d)
    assert packets.build_fresh(m).status == "PASS"
    text = packets.packet_path(m, "FRESH_CONTEXT_REVIEW").read_text(encoding="utf-8")
    assert len(text) < 20000 and "1500 files changed" in text
