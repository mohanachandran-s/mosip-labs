"""Small git helpers shared by the SDLC validators (change-scope, test-integrity, migration, evidence)."""
from __future__ import annotations

import fnmatch
import hashlib
import subprocess
from pathlib import Path


def git(repo: str | Path, *args: str, check: bool = True) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()}")
    return out.stdout


def top(repo: str | Path) -> Path:
    return Path(git(repo, "rev-parse", "--show-toplevel").strip())


def _git_z(repo: str | Path, *args: str) -> tuple[int, list[str]]:
    """NUL-separated git paths. A non-zero status means the list could not be read."""
    proc = subprocess.run(["git", "-C", str(repo), *args, "-z"], capture_output=True)
    paths = [item for item in proc.stdout.decode("utf-8", "surrogateescape").split("\0") if item]
    return proc.returncode, paths


def changed_or_wide(repo: str | Path, base: str) -> tuple[str, dict[str, str], str]:
    """`files` and the diff, or `wide` and every tracked and untracked path when the diff cannot be read.

    An unknown change list is not an empty change. If the file list itself cannot be read, this raises.
    """
    try:
        return "files", changed_files(repo, base), ""
    except (RuntimeError, OSError) as exc:
        code, tracked = _git_z(repo, "ls-files")
        other_code, others = _git_z(repo, "ls-files", "--others", "--exclude-standard")
        if code != 0 or other_code != 0:
            raise RuntimeError(f"changed files could not be listed: {exc}") from exc
        files = {path: "M" for path in tracked}
        for path in others:
            files.setdefault(path, "A")
        return "wide", files, str(exc)


def changed_files(repo: str | Path, base: str) -> dict[str, str]:
    """Working tree (committed + uncommitted + untracked) vs base: repo-relative path -> A|M|D|R."""
    root = top(repo)
    git(root, "rev-parse", "--verify", f"{base}^{{commit}}")
    out: dict[str, str] = {}
    for line in git(root, "diff", "--name-status", "-M", base).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            out[parts[-1]] = parts[0][0]
            if parts[0].startswith("R"):
                out[parts[1]] = "D"
    for path in git(root, "ls-files", "--others", "--exclude-standard").splitlines():
        out.setdefault(path, "A")
    return out


def rename_sources(repo: str | Path, base: str) -> dict[str, str]:
    """Rename target -> rename source (working tree vs base), so a moved file is diffed against where it came from."""
    root = top(repo)
    out: dict[str, str] = {}
    for line in git(root, "diff", "--name-status", "-M", base, check=False).splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].startswith("R"):
            out[parts[2]] = parts[1]
    return out


def show(repo: str | Path, ref: str, path: str) -> str | None:
    root = top(repo)
    r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{path}"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else None


def head(repo: str | Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def path_ignored(path: str, patterns: list[str]) -> bool:
    """True when `path` matches a generated-file glob (`**/git.properties`, `target/**`)."""
    path = path.replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    for pattern in patterns:
        pattern = pattern.replace("\\", "/")
        if pattern.startswith("./"):
            pattern = pattern[2:]
        if fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(name, pattern):
            return True
        if pattern.startswith("**/"):
            rest = pattern[3:]
            if fnmatch.fnmatchcase(name, rest) or fnmatch.fnmatchcase(path, rest) or path.endswith("/" + rest):
                return True
        if pattern.endswith("/**") and (path == pattern[:-3] or path.startswith(pattern[:-3] + "/")):
            return True
    return False


def generated_patterns(repo: str | Path) -> list[str]:
    """Files a build writes. `**/git.properties` is always included; `build.generated` in module.yaml adds more."""
    patterns = ["**/git.properties"]
    try:
        from .workspace import module_config
        extra = (module_config(repo).get("build") or {}).get("generated") or []
    except Exception:
        extra = []
    if isinstance(extra, str):
        extra = [extra]
    patterns.extend(str(item) for item in extra if item)
    return patterns


# I115: files only ADLC's own gates read, at gate time, so no build, test or stack run can depend on them. A change to
# one (a reviewed secrets allow-list entry) must not make every recorded run stale (EVD-002) and force a full re-run.
CONTROL_ONLY = ["**/.adlc/secrets-allow.txt"]


def dirty_paths(repo: str | Path, switched: list[str] | tuple = ()) -> list[str]:
    """Paths of the uncommitted state (tracked diff vs HEAD + untracked), generated files left out: what a run tested
    beyond its commit, so a later check can tell whether only inert files changed (EVD-019). `switched`: repo-relative
    paths a run switches and restores (EVD-025), left out too."""
    root = top(repo)
    skip = generated_patterns(repo) + CONTROL_ONLY
    names = set(git(root, "diff", "--name-only", "HEAD").splitlines())
    names |= set(git(root, "ls-files", "--others", "--exclude-standard").splitlines())
    return sorted(n for n in names if n and not path_ignored(n, skip) and n not in set(switched))


def worktree_tree(repo: str | Path) -> str:
    """I155: the git tree id of the working state (committed + uncommitted + untracked, ignored files left out),
    built in a temporary index so the real one is untouched. Equal to `<commit>^{tree}` exactly when the files are
    the same, so a later task can tell that a run tested its base commit. "" when it cannot be built."""
    import os
    import shutil
    import tempfile
    try:
        root = top(repo)
        real = Path(git(root, "rev-parse", "--git-path", "index").strip())
        real = real if real.is_absolute() else root / real
        with tempfile.TemporaryDirectory() as tmp:
            idx = Path(tmp) / "index"
            env = dict(os.environ, GIT_INDEX_FILE=str(idx))
            if real.is_file():
                # keeps the stat cache, so only changed files are hashed again; copy2 keeps the index's mtime too,
                # which git's racy-entry check needs: with a fresh mtime a same-size edit made in the second of the
                # last index write looked clean and the tree held the old blob (B215)
                shutil.copy2(real, idx)
            else:
                subprocess.run(["git", "-C", str(root), "read-tree", "HEAD"], env=env, check=True, capture_output=True)
            subprocess.run(["git", "-C", str(root), "add", "-A"], env=env, check=True, capture_output=True)
            out = subprocess.run(["git", "-C", str(root), "write-tree"], env=env, check=True, capture_output=True,
                                 text=True)
            return out.stdout.strip()
    except (RuntimeError, OSError, subprocess.CalledProcessError):
        return ""


PATHSPEC_CHARS = 6000


def _path_chunks(names: list[str], limit: int = PATHSPEC_CHARS) -> list[list[str]]:
    """B114: split a pathspec list so no git command line passes the Windows limit (32767 chars; WinError 206 with
    ~570 dirty paths on MOSIP-45835). The order is kept, so the concatenated diff is the one a single call gives."""
    chunks: list[list[str]] = []
    size = limit + 1
    for n in names:
        if size + len(n) + 3 > limit:
            chunks.append([])
            size = 0
        chunks[-1].append(n)
        size += len(n) + 3
    return chunks


def worktree_digest(repo: str | Path, switched: list[str] | tuple = ()) -> str:
    """Hash of the uncommitted state (tracked diff vs HEAD + untracked file contents). Identifies what was tested.

    Generated files (`generated_patterns`) are left out, so a build that writes `git.properties` does not make
    the evidence look stale. `switched` (B186, EVD-025): exact repo-relative paths of tracked files the run switched
    for its length and restores afterwards (a test gateway mapping); the check that reads the record requires them
    back at their staged content as of the run's start, so leaving them out hides nothing that is delivered.
    """
    root = top(repo)
    skip = generated_patterns(repo) + CONTROL_ONLY
    switched = set(switched)
    names = [n for n in git(root, "diff", "--name-only", "HEAD").splitlines()
             if n and not path_ignored(n, skip) and n not in switched]
    blob = "".join(git(root, "diff", "--binary", "HEAD", "--", *chunk) for chunk in _path_chunks(names))
    h = hashlib.sha256(blob.encode("utf-8", "replace"))
    for path in sorted(git(root, "ls-files", "--others", "--exclude-standard").splitlines()):
        if path_ignored(path, skip):
            continue
        h.update(path.encode())
        try:
            h.update((root / path).read_bytes())
        except OSError:
            pass
    return h.hexdigest()
