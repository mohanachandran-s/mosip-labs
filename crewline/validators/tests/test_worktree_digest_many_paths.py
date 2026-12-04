"""B114: worktree_digest with hundreds of dirty paths stays under the Windows command-line limit.

On MOSIP-45835 adding licence headers to ~560 Java files made every `crewline run` fail with WinError 206: all dirty
paths went to one `git diff --binary HEAD -- <paths>`. The paths are now split into chunks; the digest is unchanged.
"""
import subprocess

from crewline import gitio


def _repo(tmp_path, n):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    d = tmp_path / ("a_fairly_long_directory_name_for_java_sources_" * 2)
    d.mkdir()
    for i in range(n):
        (d / f"SomeRatherLongJavaClassNameForTesting{i:04d}.java").write_text(f"class C{i} {{}}\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "a"], cwd=tmp_path, check=True)
    for f in d.iterdir():
        f.write_text("/* MPL */\n" + f.read_text())
    return tmp_path


def test_chunks_keep_order_and_size():
    names = [f"dir/file{i}.java" for i in range(2000)]
    chunks = gitio._path_chunks(names, limit=500)
    assert [n for c in chunks for n in c] == names
    assert all(sum(len(n) + 3 for n in c) <= 500 for c in chunks)
    assert gitio._path_chunks([]) == []


def test_digest_with_600_dirty_paths(tmp_path):
    repo = _repo(tmp_path, 600)
    digest = gitio.worktree_digest(repo)
    assert len(digest) == 64
    assert gitio.worktree_digest(repo) == digest


def test_chunked_digest_equals_single_call(tmp_path, monkeypatch):
    repo = _repo(tmp_path, 40)
    whole = gitio.worktree_digest(repo)
    monkeypatch.setattr(gitio, "PATHSPEC_CHARS", 200)
    monkeypatch.setattr(gitio._path_chunks, "__defaults__", (200,))
    assert gitio.worktree_digest(repo) == whole
