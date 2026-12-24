"""Execution evidence that the model cannot fabricate.

`run` executes the command itself and writes the record; `evidence` re-checks a record against the repository
before a gate uses it.

  python -m adlc run --repo <dir> --out <task>/evidence/unit.json [--report <path>] [--env JAVA_HOME=<jdk>]
                         [--timeout <minutes>] [--stall <minutes>] [--fail-on <regex>] -- mvn -B test
  python -m adlc evidence --record <task>/evidence/unit.json --repo <dir>

Record: {command, cwd, exit_code, started_at, duration_s, commit, worktree_digest, log, report, reports, java_version, env,
         stopped}
The executable is resolved through PATH/PATHEXT (`mvn` -> `mvn.cmd` on Windows); `--env KEY=VALUE` sets a variable for
this run only (JAVA_HOME also leads PATH); `java_version` records which JDK the run used.

Reports are kept with the task: `--report` and every report the run wrote (TestRig `testng-report/`, Surefire/Failsafe
`TEST-*.xml`, `cucumber.json`, newer than the start, under the run's folder) are copied to `<out dir>/reports/<out stem>/`
and listed in `reports`, so they outlive the worktree and can be looked at later.
`--timeout` stops a run after N minutes, `--fail-on` as soon as the log matches the regex (e.g. a 401 at TestRig login,
which otherwise hangs the suite), `--stall` when the log has not grown for N minutes (a build that started a
server and waits on it - MAT-ONBOARD sat 15+ min on an idle Tomcat log - or a suite blocked on a dead endpoint); it
needs no guess of the total run time. The record says `stopped` and why.

  EVD-001  record misses a required field                                        BLOCK
  EVD-002  commit is not the repository HEAD, or the uncommitted state changed   BLOCK (stale evidence)
  EVD-003  exit_code is not 0                                                    BLOCK
  EVD-004  log or report path in the record does not exist (a kept copy counts)  BLOCK
  EVD-005  run stopped by --timeout, --stall or --fail-on                       BLOCK
  EVD-006  reports kept in <out dir>/reports/<out stem>/                          INFO
  EVD-007  a report path could not be copied                                     WARN
  EVD-008  `-f` pom is missing, or reports were also collected from its directory INFO/WARN
  EVD-009  a rerun would use a different JDK, so the passing record was kept      BLOCK
  EVD-019  still valid: only inert files (docs, task notes) changed since the run, or (I140) for a Maven build, unit
           or component run only files outside the module folder it builds (any pom.xml and .mvn/ stay inputs)  INFO
  EVD-020  pre-flight: a system run that the system_tests gate would refuse       BLOCK (before the stack starts)
  EVD-021  a test run that ignores test failures or skips tests                   WARN when recorded, BLOCK in the
           unit_tests / component_tests gate (B112)
  EVD-022  a unit run that exits 0 with no tests in its log or reports (B159)           BLOCK
  EVD-023  the unit_tests record ran fewer tests than baseline-unit.json (B168)          BLOCK in the gate
  EVD-025  a run declared a tracked file it switches and restores (--switched, B186)  INFO when recorded; BLOCK
           when the file is not back at its staged content as of the run's start (or is product source) when the
           record is checked
  EVD-026  still valid: the files are the ones the run tested (same git tree), only the commit is new (B215)  INFO
  EVD-027  a Maven run in a linked worktree gets -Dmaven.gitcommitid.skip=true when a POM uses the plugin (I190)  INFO
  EVD-028  a run refused before it started: the record and log named still hold the earlier run (I193)    BLOCK
Inert files: `*.md`, `*.adoc`, `docs/**`, LICENSE, NOTICE, `.adlc-work/**`, plus `evidence.inert` in module.yaml. A record
made before 0.12.0 has no `dirty_paths`, so for it any change is stale, as before.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from . import clip
from .gitio import changed_files, dirty_paths, head, path_ignored, worktree_digest, worktree_tree
from .result import BLOCK, INFO, WARN, Result

REQUIRED = ("command", "exit_code", "started_at", "commit", "worktree_digest", "log")


def log_sha256(path: Path) -> str:
    """Hash of the log bytes `adlc run` captured. A hand-typed record cannot match a log it did not produce."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()
REPORT_GLOBS = ("**/testng-report/*.html", "**/testng-report/*.xml", "**/surefire-reports/TEST-*.xml",
                "**/failsafe-reports/TEST-*.xml", "**/cucumber.json", "**/target/cucumber*.json")
MAX_REPORT_FILES = 200


def _new_reports(root: Path, since: float) -> list[Path]:
    """Report files the run wrote under `root` (modified after it started); node_modules and .git are skipped."""
    found: dict[Path, None] = {}
    for pattern in REPORT_GLOBS:
        for f in root.glob(pattern):
            parts = set(f.parts)
            if "node_modules" in parts or ".git" in parts or ".adlc-work" in parts:
                continue
            try:
                if f.is_file() and f.stat().st_mtime >= since - 1:
                    found[f] = None
            except OSError:
                continue
            if len(found) >= MAX_REPORT_FILES:
                return list(found)
    return list(found)


def _win_long(path: Path) -> str:
    text = str(path)
    if os.name == "nt" and not text.startswith("\\\\?\\"):
        return "\\\\?\\" + str(path.resolve())
    return text


def _maven_file(command: list[str] | None) -> str | None:
    """The `-f` / `--file` path in a Maven (or any) command, when one was passed."""
    command = command or []
    for i, tok in enumerate(command):
        if tok in ("-f", "--file") and i + 1 < len(command):
            return command[i + 1]
        if tok.startswith("--file="):
            return tok.split("=", 1)[1]
        if tok.startswith("-f") and len(tok) > 2 and not tok.startswith("--"):
            return tok[2:]
    return None


def report_roots(cwd: Path, command: list[str] | None, caller: str | None = None) -> tuple[list[Path], str]:
    """Directories to scan for reports. A relative `-f` is tried from the caller's cwd, then from `--cwd`."""
    roots = [cwd]
    raw = _maven_file(command)
    if not raw:
        return roots, ""
    p = Path(raw)
    if not p.is_absolute():
        from_caller = Path(caller) / p if caller else None
        from_cwd = cwd / p
        if from_caller and from_caller.exists():
            p = from_caller
        else:
            p = from_cwd
    if not p.exists():
        return roots, f"-f {raw} does not exist; reports were collected only under {cwd}"
    root = (p.parent if p.is_file() else p).resolve()
    if root != cwd.resolve():
        roots.append(root)
    return roots, ""


def keep_reports(out: Path, cwd: Path, since: float, report: str | None,
                 command: list[str] | None = None, caller: str | None = None) -> tuple[list[str], list[str], str]:
    """Copy the run's reports to <out dir>/reports/<out stem>/. A path that cannot be copied is skipped.

    Returns (kept paths, skipped messages, a note when `-f` changed where reports were collected).
    """
    dest = out.resolve().parent / "reports" / out.stem
    roots, note = report_roots(cwd, command, caller)
    sources: list[tuple[Path, Path]] = []
    if report and Path(report).exists():
        r = Path(report).resolve()
        files = [r] if r.is_file() else [f for f in r.rglob("*") if f.is_file()][:MAX_REPORT_FILES]
        sources += [(f, f.relative_to(r.parent)) for f in files]
    for root in roots:
        for f in _new_reports(root, since):
            try:
                sources.append((f, f.resolve().relative_to(root.resolve())))
            except ValueError:
                sources.append((f, Path(f.name)))
    if not sources:
        return [], [], note
    kept: list[str] = []
    skipped: list[str] = []
    if dest.exists():
        # B113: surefire report names push the kept copy past MAX_PATH (262-265 chars on MOSIP-45835); a plain rmtree
        # removed the short ones, failed on the rest with WinError 145 and the whole run ended NOT_RUN.
        try:
            shutil.rmtree(_win_long(dest))
        except OSError as e:
            skipped.append(f"old reports in {dest} not cleared ({e}); new copies overwrite them")
    for src, rel in sources:
        target = dest / rel
        if str(target) in kept:
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            kept.append(str(target))
        except OSError:
            try:
                Path(_win_long(target.parent)).mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, _win_long(target))
                kept.append(str(target))
            except OSError as e:
                skipped.append(f"{rel}: {e}")
    return kept, skipped, note


def _fail_on_hit(pattern: re.Pattern[str], text: str) -> str:
    """The first match whose line does not start with PASS, with its line number. A smoke check's own PASS line is not a failure."""
    cursor = 0
    while True:
        m = pattern.search(text, cursor)
        if not m:
            return ""
        start = text.rfind("\n", 0, m.start()) + 1
        end = text.find("\n", m.end())
        line = text[start: end if end >= 0 else None]
        if not line.lstrip().startswith("PASS"):
            number = text[:m.start()].count("\n") + 1
            return f"--fail-on matched line {number}: {m.group(0)[:120]}"
        cursor = m.end() + (0 if m.end() > m.start() else 1)
        if cursor > len(text):
            return ""


class _Tree:
    """B129: every process the run starts, so a stop takes all of them. On Windows a Job Object (Git Bash children lose
    their Windows parent link, so `taskkill /T` missed `bash -> run-local.sh -> docker compose` and the orphaned
    `docker compose down` blocked the next run); elsewhere a process group. I83: the job is kill-on-close while the
    command runs, so when adlc itself is killed (Claude Code reaping a background shell on low memory) Windows
    takes mvn and its surefire fork with it. close() clears the flag first: a stack the command starts on purpose
    (run-local.sh start) still outlives a normal exit."""

    KILL_ON_CLOSE = 0x2000                                  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

    def __init__(self) -> None:
        self.job = None

    @staticmethod
    def _limits(job, flags: int) -> bool:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        info = Extended()
        info.BasicLimitInformation.LimitFlags = flags
        k32 = ctypes.windll.kernel32
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        return bool(k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)))  # 9: extended

    def popen_kwargs(self) -> dict:
        if os.name == "nt":
            return {"creationflags": 0x00000004}            # CREATE_SUSPENDED: no child starts before it is in the job
        return {"start_new_session": True}

    def adopt(self, proc: subprocess.Popen) -> None:
        if os.name != "nt":
            return
        import ctypes
        k32, nt = ctypes.windll.kernel32, ctypes.windll.ntdll
        handle = int(getattr(proc, "_handle", 0))
        try:
            job = k32.CreateJobObjectW(None, None)
            if job and k32.AssignProcessToJobObject(job, handle):
                self.job = job
                self._limits(job, self.KILL_ON_CLOSE)
        finally:
            nt.NtResumeProcess(handle)                       # always resume, in a job or not

    def kill(self, proc: subprocess.Popen) -> None:
        if self.job is not None:
            import ctypes
            ctypes.windll.kernel32.TerminateJobObject(self.job, 1)
        if os.name != "nt":
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                pass
        _kill(proc)

    def close(self) -> None:
        if self.job is not None:
            import ctypes
            self._limits(self.job, 0)                        # a normal exit: what the command left running stays
            ctypes.windll.kernel32.CloseHandle(self.job)
            self.job = None


def _watch(argv: list[str], cwd: str, env: dict, log: Path, timeout_min: float | None,
           fail_on: str | None, stall_min: float | None = None, tick: float = 1.0) -> tuple[int, str]:
    """Run with the log on disk; stop on timeout, on a log idle for `stall_min`, or when the log matches `fail_on`.
    Returns (exit code, why stopped)."""
    pattern = re.compile(fail_on) if fail_on else None
    deadline = time.monotonic() + timeout_min * 60 if timeout_min else None
    with log.open("w", encoding="utf-8", errors="replace") as fh:
        tree = _Tree()
        proc = subprocess.Popen(argv, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, shell=False, env=env,
                                **tree.popen_kwargs())
        tree.adopt(proc)
        if not pattern and not deadline and not stall_min:
            code = proc.wait()
            tree.close()
            return code, ""
        pos, why = 0, ""
        size, grew = -1, time.monotonic()
        while proc.poll() is None:
            time.sleep(tick)
            if stall_min:
                fh.flush()
                now_size = log.stat().st_size
                if now_size != size:
                    size, grew = now_size, time.monotonic()
                elif time.monotonic() - grew > stall_min * 60:
                    why = f"--stall: log idle for {stall_min:g} min (last output at {size} bytes)"
            if pattern:
                with log.open("rb") as rd:
                    rd.seek(max(pos - 4096, 0))          # overlap, so a match split across reads is still seen
                    chunk = rd.read()
                    pos = rd.tell()
                hit = _fail_on_hit(pattern, chunk.decode("utf-8", errors="replace"))
                if hit:
                    why = hit
            if not why and deadline and time.monotonic() > deadline:
                why = f"--timeout {timeout_min:g} min"
            if why:
                tree.kill(proc)
                break
        fh.flush()
        code = proc.wait()
        tree.close()
        if pattern and not why:
            try:
                why = _fail_on_hit(pattern, log.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                why = ""
        return code, why


def _kill(proc: subprocess.Popen) -> None:
    """Stop the process and its children (a TestRig JVM started by mvn.cmd outlives a plain kill on Windows)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        else:
            proc.kill()
    except (OSError, subprocess.TimeoutExpired):
        proc.kill()


def _with_module_env(repo: str, env: list[str] | None) -> list[str]:
    """Apply `build.java_home` from module.yaml when the caller did not pass JAVA_HOME."""
    env = list(env or [])
    if any(item.startswith("JAVA_HOME=") for item in env):
        return env
    try:
        from .workspace import module_config
        home = (module_config(repo).get("build") or {}).get("java_home")
    except Exception:
        home = None
    if home:
        env.append(f"JAVA_HOME={home}")
    return env


def _exclude_digest(repo: str) -> str:
    """Hash of the exclude rules. A later edit can hide untracked files from the worktree digest."""
    import hashlib
    root = Path(repo)
    try:
        from .gitio import top
        root = top(repo)
    except RuntimeError:
        pass
    h = hashlib.sha256()
    for rel in (".gitignore", ".git/info/exclude", ".git/config"):
        h.update(rel.encode())
        try:
            h.update((root / rel).read_bytes())
        except OSError:
            h.update(b"-")
    return h.hexdigest()


def _place_cwd(repo: str, cwd: str | None) -> tuple[str | None, str]:
    """A checkout path with a space uses build.path_alias when that directory exists. ADLC Framework does not create a subst drive."""
    if " " not in str(repo):
        return cwd, ""
    try:
        from .workspace import module_config
        alias = (module_config(repo).get("build") or {}).get("path_alias")
    except Exception:
        alias = None
    if cwd is None and alias and Path(alias).is_dir():
        return str(Path(alias)), ""
    if alias and not Path(alias).is_dir():
        return cwd, f"build.path_alias {alias} is not a directory; repo path contains a space"
    if not alias:
        return cwd, (f"repo path contains a space ({repo}). Record build.path_alias as a directory junction; "
                     "ADLC Framework will not create a subst drive.")
    return cwd, ""


def _use_reactor_cache(command: list[str], out: str) -> tuple[list[str], str]:
    """A recorded `mvn install` means a later `-am` test does not rebuild the reactor."""
    if "-am" not in command:
        return command, ""
    marker = Path(out).parent / "reactor-install.json"
    try:
        rec = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return command, ""
    if rec.get("exit_code") not in (0, "0"):
        return command, ""
    return [c for c in command if c != "-am"], "dropped -am; reactor-install.json already passed"


def _checks(log: Path) -> list[dict]:
    found = []
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return found
    for line in lines:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0] in ("PASS", "FAIL", "ERROR", "SKIP"):
            found.append({"status": parts[0], "name": parts[1]})
    return found


def _changed_since(out: str, env: list[str] | None, cwd: str) -> list[str]:
    previous = sorted(Path(out).parent.glob("*.json"))
    if not previous:
        return []
    try:
        prior = json.loads(previous[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    changes = []
    old_env = prior.get("env") or []
    new_env = sorted(p.partition("=")[0] for p in (env or []))
    if old_env != new_env:
        changes.append("env")
    pom = Path(cwd) / "pom.xml"
    if pom.is_file():
        text = pom.read_text(encoding="utf-8", errors="replace")[:500]
        if text != (prior.get("pom_text_sample") or ""):
            changes.append("pom.xml")
    return changes


def _worktree_commit_id(command: list[str], repo: str, cwd: str | None = None) -> tuple[list[str], str]:
    """I190: in a linked git worktree the git-commit-id plugin cannot read the repository (`.git` is a file), so the
    build fails. CONFIG-FILES-SPLIT's two API rig builds failed for it; each session rediscovered the flag. When the
    command is Maven, the checkout is a linked worktree and a POM uses the plugin, the skip flag is added and said."""
    if not command or not Path(command[0]).name.lower().startswith(("mvn", "mvnw")):
        return command, ""
    if any("gitcommitid.skip" in a or "git-commit-id" in a and "skip" in a for a in command):
        return command, ""
    from .gitio import git as _git
    where = cwd or repo
    try:
        git_dir = Path(_git(where, "rev-parse", "--absolute-git-dir").strip()).resolve()
        common = Path(_git(where, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()).resolve()
    except (RuntimeError, OSError):
        return command, ""
    if git_dir == common:
        return command, ""
    try:
        poms = _git(where, "ls-files", "--", "pom.xml", "*/pom.xml").splitlines()
        root = Path(_git(where, "rev-parse", "--show-toplevel").strip())
        uses = any("git-commit-id" in (root / p).read_text(encoding="utf-8", errors="replace") for p in poms[:200])
    except (RuntimeError, OSError):
        return command, ""
    if not uses:
        return command, ""
    return command[:1] + ["-Dmaven.gitcommitid.skip=true"] + command[1:], (
        "added -Dmaven.gitcommitid.skip=true: this checkout is a linked git worktree, where the git-commit-id plugin "
        "cannot read the repository")


def _isolate_maven(command: list[str], out: str) -> tuple[list[str], str]:
    """`mvn install` writes the task's own repository, not ~/.m2."""
    exe = Path(command[0]).name.lower()
    if exe not in ("mvn", "mvn.cmd", "mvn.bat") or "install" not in command:
        return command, ""
    if any(str(c).startswith("-Dmaven.repo.local") for c in command):
        return command, ""
    folder = Path(out).parent
    if folder.name != "evidence":
        return command, "mvn install without -Dmaven.repo.local writes ~/.m2; pass -Dmaven.repo.local=<task>/m2"
    local = folder.parent / "m2"
    local.mkdir(parents=True, exist_ok=True)
    added = [f"-Dmaven.repo.local={local}"]
    note = f"mvn install uses {local}"
    # B172: an empty task cache re-downloads every dependency (30+ min, 600+ MB). Maven 3.9's
    # read-only tail reads what ~/.m2 already holds; installs still land only in the task cache.
    shared = Path.home() / ".m2" / "repository"
    if shared.is_dir() and not any(str(c).startswith("-Dmaven.repo.local.tail") for c in command):
        added.append(f"-Dmaven.repo.local.tail={shared}")
        note += f", reading {shared} first (needs Maven 3.9+)"
    return [command[0], *added, *command[1:]], note


IGNORES_TESTS = re.compile(
    r"-D(maven\.test\.failure\.ignore|testFailureIgnore|surefire\.testFailureIgnore|failsafe\.testFailureIgnore)"
    r"(=true)?(\s|$|['\"])"
    r"|-D(skipTests|maven\.test\.skip|skipITs|skipUTs)(=true)?(\s|$|['\"])"
    r"|(^|\s)-x\s+test\b|--exclude-task\s+test\b"
    r"|\|\|\s*(true|exit\s+0|:)(\s|$|['\";)])"
    r"|(^|\s)--continue-on-collection-errors\b",
    re.I)


def ignores_tests(command: str) -> str:
    """B112: the part of a command that makes a red test run exit 0 (or not run tests at all), else ''."""
    m = IGNORES_TESTS.search(" " + (command or "") + " ")
    return m.group(0).strip() if m else ""


def _evidence_records(folder: Path) -> list[dict]:
    """Every run record in an evidence folder, with or without a .json suffix (B109: `--out step1-x` wrote one)."""
    rows = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() in (".log", ".md", ".txt", ".xml", ".html"):
            continue
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        if isinstance(rec, dict) and "command" in rec:
            when = str(rec.get("started_at") or "") or datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            rows.append({**rec, "_when": when})
    return rows


def _repeat_failures(out: str, command: list[str], digest: str = "") -> int:
    """Failures of this exact command, on the current worktree state, since anything else last succeeded here.

    B109: a rebuilt jar or a restarted stack between the failures and the retry is a change the digest cannot see (the
    artifact is git-ignored), so the third run was refused although its inputs differed. A different command that
    succeeded after the failures (the build, the stack start) starts the count again; an identical retry with nothing
    done in between is still refused.

    B117: a failure recorded on a different worktree digest ran on different sources (a fixed YAML, an edited class),
    so it does not count against the retry either. Records without a digest still count."""
    folder = Path(out).parent
    sig = " ".join(command)
    if not folder.is_dir():
        return 0
    rows = _evidence_records(folder)
    reset = max((r["_when"] for r in rows if r.get("command") != sig and r.get("exit_code") == 0), default="")
    return sum(1 for r in rows if r.get("command") == sig and r.get("exit_code") not in (0, None) and r["_when"] > reset
               and not (digest and r.get("worktree_digest") and r.get("worktree_digest") != digest))


def _digest_or_empty(repo: str) -> str:
    try:
        return worktree_digest(repo)
    except Exception:
        return ""


def _wsl_bash(command: list[str]) -> str:
    """B87: on Windows `bash` can resolve to System32/WindowsApps (WSL), not Git Bash, and fail before anything runs."""
    if os.name != "nt" or not command or Path(command[0]).name.lower() not in ("bash", "bash.exe"):
        return ""
    import shutil
    found = shutil.which(command[0]) or ""
    low = found.lower().replace("/", "\\")
    if "\\system32\\" in low or "\\windowsapps\\" in low:
        return (f"`{command[0]}` resolves to {found} (WSL), not Git Bash: "
                "pass Git Bash's full path, e.g. \"C:\\Program Files\\Git\\bin\\bash.exe\"")
    return ""


INERT = ["*.md", "*.adoc", "docs/**", "LICENSE", "NOTICE", ".adlc-work/**"]


def _inert_patterns(repo: str) -> list[str]:
    try:
        from .workspace import module_config
        extra = (module_config(repo).get("evidence") or {}).get("inert") or []
    except Exception:
        extra = []
    return INERT + ([extra] if isinstance(extra, str) else list(extra))


# I140: a Maven build, unit or component run reads the module tree it builds (`-f admin/pom.xml` -> admin/), so a file
# outside it (a rig YAML under api-test/, a seed script, a chart) cannot change its result. Any pom.xml and the
# Maven wrapper stay inputs wherever they are: a parent POM may sit above the module.
MODULE_KINDS = ("build", "unit", "component")
# B234: a smoke or system run tests the deployed stack, built from main code; unit test sources and resources are not
# in it, so changing them leaves the run valid (CONFIG-FILES-SPLIT reran smoke and both rigs, ~30 minutes, for that)
STACK_KINDS = ("system", "smoke")
UNIT_TEST_SOURCES = ("src/test/**", "**/src/test/**")
BUILD_FILES = ["pom.xml", "**/pom.xml", ".mvn/**", "mvnw", "mvnw.cmd"]


def _argv(rec: dict) -> list[str]:
    argv = rec.get("argv")
    if isinstance(argv, list):
        return [str(a) for a in argv]
    return str(rec.get("command") or "").split()


def kind_from_name(record: str | Path) -> str | None:
    """B232: the kind a record's file name gives (evidence/build.json -> build). REVIEW-ROUND-2 recorded build.json and
    unit.json with `adlc run --out` and no kind, so I140's rule (a Maven run reads only the module it builds) never
    applied: edits to `.adlc/` files at the repository root made the build stale and it was rebuilt (5 minutes)."""
    name = Path(record).name.lower()
    for kind, prefix in (("build", "build"), ("unit", "unit"), ("component", "component")):
        if name.startswith(prefix) and name.endswith((".json", ".log")):
            return kind
    return None


def input_root(rec: dict, repo: str) -> str:
    """Repo-relative folder a Maven build/unit/component run builds; "" when the run reads the whole repository (or
    its kind or tool is not one whose inputs are known)."""
    if (rec.get("kind") or kind_from_name(str(rec.get("log") or ""))) not in MODULE_KINDS:
        return ""
    argv = _argv(rec)
    if not argv or not Path(argv[0]).name.lower().startswith(("mvn", "mvnw")):
        return ""
    from .gitio import top
    try:
        root = Path(top(repo)).resolve()
    except RuntimeError:
        return ""
    base = Path(rec.get("cwd") or repo)
    pom = ""
    for i, a in enumerate(argv):
        if a in ("-f", "--file") and i + 1 < len(argv):
            pom = argv[i + 1]
        elif a.startswith("--file="):
            pom = a.split("=", 1)[1]
    folder = base
    if pom:
        p = Path(pom) if Path(pom).is_absolute() else base / pom
        folder = p if p.is_dir() or not p.suffix else p.parent
    try:
        rel = folder.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return ""
    return "" if rel in ("", ".") else rel


def scope_changes(rec: dict, repo: str) -> tuple[list[str], str, list[str]]:
    """(paths changed since the run, why they leave it valid, []) when none can change its result; ([], "", hits)
    otherwise, with `hits` the changed inputs (empty when the record cannot tell: without `dirty_paths` the tested
    uncommitted state is unknown, so it stays stale)."""
    if "dirty_paths" not in rec or not rec.get("commit"):
        return [], "", []
    try:
        paths = set(changed_files(repo, rec["commit"])) | set(rec.get("dirty_paths") or [])
    except RuntimeError:
        return [], "", []
    if not paths:
        return [], "", []
    inert, root = _inert_patterns(repo), input_root(rec, repo)
    if (rec.get("kind") or "") in STACK_KINDS:
        inert = list(inert) + list(UNIT_TEST_SOURCES)
    outside, hits = [], []
    for p in sorted(paths):
        if path_ignored(p, inert):
            continue
        if root and not (p == root or p.startswith(root + "/")) and not path_ignored(p, BUILD_FILES):
            outside.append(p)
            continue
        hits.append(p)
    comments = [p for p in hits if _comments_only_since(rec, repo, p)]
    hits = [p for p in hits if p not in comments]
    if hits:
        return [], "", hits
    why = (f"only files outside {root}/, which this run builds, or inert files changed" if outside
           else "only inert files changed")
    if comments:
        why = why.replace("inert files changed", f"inert files changed, the other {len(comments)} file(s) as tested or "
                                                 "changed only in comments")
    return sorted(paths), why, []


def _comments_only_since(rec: dict, repo: str, path: str) -> bool:
    """I192: `path` differs from what the run tested only in comments and layout. A reviewer's Javadoc fix after a
    13-minute suite made the build and unit records stale. The tested content is the record's `tree` (the working
    state at the run, I155), or its commit for a file that was not dirty then; a new or deleted file is not."""
    from .comment_only import code_of
    from .gitio import git as _git, top as _top
    ref = rec.get("tree") or ("" if path in (rec.get("dirty_paths") or []) else rec.get("commit") or "")
    if not ref:
        return False
    try:
        root = _top(repo)
    except RuntimeError:
        return False
    try:
        old = _git(root, "show", f"{ref}:{path}")
    except RuntimeError:
        old = None                                     # not in what was tested: deleted (or not yet added) then
    target = Path(root) / path
    try:
        new = target.read_text(encoding="utf-8") if target.is_file() else None
    except (OSError, UnicodeDecodeError):
        return False
    if old is None or new is None:
        # B235: a file the run's uncommitted work had deleted, and that is still deleted, did not change. Every file
        # dirty at the run counted as changed, so seven guide edits after CONFIG-FILES-SPLIT's suite made its unit,
        # smoke and Helm records stale (the work deletes the old security classes) and the whole 35-minute run again.
        return old is None and new is None and ref == rec.get("tree")
    if old == new:
        return True                                    # dirty at the run, untouched since
    a, b = code_of(path, old), code_of(path, new)
    return a is not None and a == b


def _only_inert_changes(rec: dict, repo: str) -> list[str]:
    """Paths that changed since the run, when none of them is an input of it (inert files, or for a Maven
    build/unit/component run files outside the module it builds); [] otherwise."""
    return scope_changes(rec, repo)[0]


def _not_restored(rec: dict, repo: str, swapped: list[str]) -> list[str]:
    """B186: switched files whose content now differs from the staged blob recorded when the run started. A record
    from before `switched_index` falls back to the stricter test: no change against HEAD at all."""
    from .gitio import dirty_paths as _dirty, git as _git, top as _top
    start = rec.get("switched_index") or {}
    try:
        if not start:
            return sorted(set(swapped) & set(_dirty(repo)))
        root = _top(repo)
        left = []
        for p in swapped:
            f = root / p
            now = _git(root, "hash-object", "--", p).strip() if f.is_file() else ""
            if not now or now != start.get(p):
                left.append(p)
        return left
    except RuntimeError:
        return list(swapped)


def _switched_paths(repo: str, cwd: str | None, given: list[str]) -> tuple[list[str], str]:
    """B186: `--switched` paths as repo-relative names, or the reason one is refused. Only a tracked file outside any
    `src/` folder qualifies: a run-time switch (a test gateway mapping), never product or test source."""
    if not given:
        return [], ""
    from .gitio import git, top
    root = top(repo)
    out = []
    for item in given:
        p = Path(item)
        cands = [p] if p.is_absolute() else [Path(cwd or repo) / p, Path(repo) / p, root / p]
        found = next((c for c in cands if c.is_file()), None)
        if found is None:
            return [], f"--switched {item}: no such file"
        try:
            rel = found.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return [], f"--switched {item}: outside the repository"
        if "src" in rel.split("/")[:-1]:
            return [], f"--switched {rel}: product or test source cannot be switched out of the digest"
        if not git(root, "ls-files", "--", rel).strip():
            return [], f"--switched {rel}: not a tracked file"
        out.append(rel)
    return sorted(set(out)), ""


def _system_preflight(out: str, cwd: str, command: str = "") -> str:
    """What the system_tests gate (SYS-001/002) would refuse, checked before a long stack run (I55)."""
    outp = Path(out).resolve()
    manifest_path = outp.parent.parent / "task-manifest.json"
    if not manifest_path.is_file():
        return ""
    if outp.parent.name == "evidence" and not outp.name.startswith("system-tests"):
        return f"the record must be named evidence/system-tests[-<suite>].json for the gate to find it (not {outp.name})"
    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
        from . import systest
        stack = systest.module_stack(doc)
    except Exception:
        return ""
    here = str(Path(cwd).resolve())
    if stack["system"] and not any(systest.ran_in({"cwd": here}, root, p) or systest.runner_for(command, here, p)
                                   for root, p in stack["system"]):
        names = ", ".join(sorted({p for _, p in stack["system"]}))
        return f"--cwd {cwd} is not inside a system-test suite of the task's repositories ({names}) (SYS-002)"
    return ""


def _started_at(out: str | Path) -> str | None:
    try:
        return str(json.loads(Path(out).read_text(encoding="utf-8")).get("started_at") or "")
    except (OSError, ValueError):
        return None


def _says_not_started(out: str | Path, before: str | None, res: Result) -> Result:
    """I193: a run refused before it started left the previous record and log under the same name, and a script that
    read the log next reported the old pass counts as the new run's. Say so on the first line."""
    if before is None or _started_at(out) != before or res.status == "PASS":
        return res
    note = f"NOT STARTED: {Path(out).name} and its log still hold the run of {before or 'an earlier time'}"
    res.summary = f"{note}; {res.summary}" if res.summary else note
    res.add("EVD-028", BLOCK if res.status != "NOT_RUN" else INFO, note + ", not a new result")
    return res


def capture(repo: str, out: str, command: list[str], report: str | None = None, cwd: str | None = None,
            env: list[str] | None = None, timeout_min: float | None = None, fail_on: str | None = None,
            stall_min: float | None = None, role: str | None = None, kind: str | None = None,
            caller: str | None = None, switched: list[str] | None = None, expects: list[str] | None = None) -> Result:
    before = _started_at(out)
    return _says_not_started(out, before, _capture(repo, out, command, report, cwd, env, timeout_min, fail_on,
                                                   stall_min, role, kind, caller, switched, expects))


def _capture(repo: str, out: str, command: list[str], report: str | None = None, cwd: str | None = None,
            env: list[str] | None = None, timeout_min: float | None = None, fail_on: str | None = None,
            stall_min: float | None = None, role: str | None = None, kind: str | None = None,
            caller: str | None = None, switched: list[str] | None = None, expects: list[str] | None = None) -> Result:
    res = Result("run", inputs={"repo": repo, "command": " ".join(command)})
    if not command:
        return Result.not_run("run", "no command given (put it after --)")
    if _repeat_failures(out, command) >= 2 and _repeat_failures(out, command, _digest_or_empty(repo)) >= 2:
        res.add("EVD-013", BLOCK, "the same command already failed twice with nothing changed since: hand back instead of a third "
                "identical run",
                remediation="fix the cause first; a different command that succeeds afterwards (a rebuild, a stack "
                            "restart) is recorded as the change and allows the retry")
        return res.finish()
    wsl = _wsl_bash(command)
    if wsl:
        res.add("EVD-018", WARN, wsl)
    command, commit_id_note = _worktree_commit_id(command, repo, cwd)
    if commit_id_note:
        res.add("EVD-027", INFO, commit_id_note)
    command, maven_note = _isolate_maven(command, out)
    command, reactor_note = _use_reactor_cache(command, out)
    if reactor_note:
        res.add("EVD-016", INFO, reactor_note)
    res.inputs["command"] = " ".join(command)
    if maven_note:
        res.add("EVD-014", WARN if "writes" in maven_note else INFO, maven_note)
    from . import stack
    if stack.local_command(command):
        hosts = stack.check(cwd or repo)
        res.findings += hosts.findings
        if hosts.status == "FAIL":
            return res.finish()
    if kind == "system":
        why = _system_preflight(out, cwd or repo, " ".join(command))
        if why:
            res.add("EVD-020", BLOCK, f"not started: {why}", remediation="fix this first; the run would be refused after it ran")
            return res.finish()
    env = _with_module_env(repo, env)
    try:
        child = clip.child_env(env)
    except ValueError as e:
        return Result.not_run("run", str(e))
    cwd, space_note = _place_cwd(repo, cwd)
    if space_note:
        res.add("EVD-011", INFO, space_note)
    swapped, why = _switched_paths(repo, cwd, switched or [])
    if why:
        res.add("EVD-025", BLOCK, f"not started: {why}",
                remediation="--switched takes a tracked file outside src/ that the run switches and restores")
        return res.finish()
    outp = Path(out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    log = outp.with_suffix(".log")
    rec = {"command": " ".join(command), "argv": command, "cwd": str(Path(cwd or repo).resolve()),
           "repo": str(Path(repo).resolve()),
           "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "commit": head(repo), "worktree_digest": worktree_digest(repo, swapped),
           "dirty_paths": dirty_paths(repo, swapped), "tree": "" if swapped else worktree_tree(repo),
           "exclude_digest": _exclude_digest(repo), "log": str(log.resolve())}
    if swapped:
        from .gitio import git as _git, top as _top
        root = _top(repo)
        rec["switched_paths"] = swapped
        # B186: the staged blob is the file's delivered state, whether the switch happens before `adlc run` or
        # inside its command, and whether or not the branch changes the file. The check requires it back there.
        rec["switched_index"] = {p: _git(root, "rev-parse", f":{p}").strip() for p in swapped}
        res.add("EVD-025", INFO, "left out of the tree digest as switched for the run and restored after it: "
                                 + ", ".join(swapped) + " (the record's check requires them back at their staged "
                                 "content as it was when the run started)")
    if role:
        rec["role"] = role
    if expects:                                         # B219: the status codes the command asserts (MAN-024 reads them)
        rec["expects"] = sorted({str(e).strip() for e in expects if str(e).strip()})
    if kind:
        rec["kind"] = kind
        gate = {"build": "build", "unit": "unit_tests", "component": "component_tests",
                "system": "system_tests", "dependency-security": "dependency_security"}.get(kind)
        if gate:
            res.add("EVD-015", INFO, f"this record could satisfy gate {gate}")
    ignored = ignores_tests(" ".join(command)) if (kind in ("unit", "component") or
                                                   re.match(r"(unit|component)", Path(out).name)) else ""
    if ignored:
        rec["tests_ignored"] = ignored
        res.add("EVD-021", WARN, f"`{ignored}` lets failing tests exit 0: this record cannot pass the test gate",
                remediation="run without it; report the failures instead")
    if env:
        rec["env"] = sorted(p.partition("=")[0] for p in env)       # names only: values may be secrets
    if child.get("JAVA_HOME"):
        rec["env_values"] = {"JAVA_HOME": child["JAVA_HOME"]}       # a path, not a secret; a rerun reuses it
    jv = clip.java_version(child)
    if jv:
        rec["java_version"] = jv
    t0, wall0 = time.monotonic(), time.time()
    try:
        rec["exit_code"], stopped = _watch(clip.resolve_argv(command, child), rec["cwd"], child, log, timeout_min, fail_on,
                                           stall_min)
    except OSError as e:
        return Result.not_run("run", f"could not start {command[0]}: {e}")
    except re.error as e:
        return Result.not_run("run", f"--fail-on is not a valid regex: {e}")
    rec["duration_s"] = round(time.monotonic() - t0, 1)
    if stopped:
        rec["stopped"] = stopped
    if report:
        rec["report"] = str(Path(report).resolve())
    kept, skipped, note = keep_reports(outp, Path(rec["cwd"]), wall0, report, command, caller)
    checks = _checks(log)
    if checks:
        rec["checks"] = checks
    changed = _changed_since(out, env, rec["cwd"])
    if changed:
        rec["changed_since_previous_run"] = changed
    pom = Path(rec["cwd"]) / "pom.xml"
    if pom.is_file():
        rec["pom_text_sample"] = pom.read_text(encoding="utf-8", errors="replace")[:500]
    for msg in skipped:
        res.add("EVD-007", WARN, f"report not kept: {msg}")
    if note:
        res.add("EVD-008", WARN, note)
    if kept:
        rec["reports"] = kept
        res.add("EVD-006", INFO, f"{len(kept)} report file(s) kept in {outp.resolve().parent / 'reports' / outp.stem}")
    try:
        rec["log_sha256"] = log_sha256(log)
    except OSError:
        pass
    outp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    res.inputs.update(record=str(outp), exit_code=rec["exit_code"])
    try:
        res.add("CLIP-002", INFO, clip.digest_text(log.read_text(encoding="utf-8", errors="replace"), str(log)),
                path=str(log))
    except OSError:
        pass
    if stopped:
        res.add("EVD-005", BLOCK, f"stopped: {stopped} (log {log})")
    elif rec["exit_code"] != 0 and role != "baseline":
        res.add("EVD-003", BLOCK, f"exit code {rec['exit_code']} (log {log})")
    elif rec["exit_code"] != 0:
        res.add("EVD-003", INFO, f"baseline exit code {rec['exit_code']} (log {log})")
    if kind == "system":
        found = report or next((k for k in kept or [] if Path(k).name == "testng-results.xml"), None)
        counts = case_counts(log, found)
        ran = counts.get("total") if counts else None
        if counts:
            rec["cases"] = counts
            outp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
            res.add("EVD-017", INFO, "cases: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
        if not ran:
            res.add("EVD-012", BLOCK, "system-test record has no parsed report or 0 executed cases",
                    remediation="keep the TestNG or Surefire report; a runner that exits 0 with no cases is not a pass")
    elif kind == "unit" and rec["exit_code"] == 0 and not stopped:
        # B159: `cmd /c "..."` under Git Bash became `cmd C:/` and exited 0 in 1s with no Maven run; the record
        # looked like a passing baseline. A unit run that exits 0 must show the tests it ran.
        kept_dir = outp.resolve().parent / "reports" / outp.stem
        counts = case_counts(log, str(kept_dir) if kept_dir.is_dir() else None)
        if counts:
            rec["cases"] = counts
            outp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
            res.add("EVD-017", INFO, "cases: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
        if not counts.get("total"):
            rec["cases"] = {"total": 0}
            outp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
            res.add("EVD-022", BLOCK, f"unit run exited 0 in {rec['duration_s']}s but its log shows no tests run",
                    remediation="the command did not reach the tests (check the shell: under Git Bash write `cmd //c`, "
                                "or call `mvn.cmd` directly); a run with 0 tests is not a unit result")
    return res.finish()


TESTNG_TOTALS = re.compile(r"<testng-results\b[^>]*>", re.S)
TESTRIG_LINE = re.compile(r"TestRig:\s*total=(\d+)\s+passed=(\d+)\s+failed=(\d+)\s+skipped=(\d+)")


def _attr(tag: str, name: str) -> int | None:
    m = re.search(rf'\b{name}="(\d+)"', tag)
    return int(m.group(1)) if m else None


def case_counts(log: Path, report: str | None) -> dict[str, int]:
    """Cases a system-test run executed: total, passed, failed, skipped where the source says. {} when none is found.

    Order of trust (B89): a TestNG `testng-results.xml` root (total/passed/failed/skipped), the MOSIP TestRig summary
    line `TestRig: total=N passed=… failed=… skipped=…`, JUnit/Surefire XML files summed (`tests`/`failures`/`errors`/
    `skipped` per file, every file), then the largest Maven `Tests run: N` line.
    """
    files: list[Path] = []
    if report:
        path = Path(report)
        try:
            files = [path] if path.is_file() else sorted(path.rglob("*.xml")) if path.is_dir() else []
        except OSError:
            files = []
    texts = []
    for f in files:
        try:
            texts.append(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    for text in texts:
        m = TESTNG_TOTALS.search(text)
        if m and _attr(m.group(0), "total") is not None:
            tag = m.group(0)
            return {k: v for k in ("total", "passed", "failed", "skipped") if (v := _attr(tag, k)) is not None}
    try:
        log_text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        log_text = ""
    lines = TESTRIG_LINE.findall(log_text)
    if lines:
        t, p, f, s = (int(x) for x in lines[-1])
        return {"total": t, "passed": p, "failed": f, "skipped": s}
    # B168: Maven's own module summaries before the kept XML, which can miss a module (PMS-INTO-ADMIN full run:
    # reports 2993, log 3437)
    plain = ANSI.sub("", log_text)
    modules = MAVEN_SUMMARY.findall(plain)
    junit = [m.group(0) for text in texts for m in re.finditer(r"<testsuite\b[^>]*>", text)]
    if junit and not modules:
        total = sum(_attr(t, "tests") or 0 for t in junit)
        failed = sum((_attr(t, "failures") or 0) + (_attr(t, "errors") or 0) for t in junit)
        skipped = sum(_attr(t, "skipped") or 0 for t in junit)
        return {"total": total, "passed": max(total - failed - skipped, 0), "failed": failed, "skipped": skipped}
    # B168: a multi-module Maven build prints one summary per module ("Tests run: N, Failures: F, Errors: E,
    # Skipped: S" with no "Time elapsed"); the largest single line was one module (admin 2202 of a ~3300 baseline).
    if modules:
        total, fail, err, skipped = (sum(int(m[i]) for m in modules) for i in range(4))
        return {"total": total, "passed": max(total - fail - err - skipped, 0), "failed": fail + err, "skipped": skipped,
                "modules": len(modules)}
    found = [int(n) for n in re.findall(r"Tests run:\s*(\d+)", log_text + "\n".join(texts))]
    return {"total": max(found)} if found else {}


ANSI = re.compile(r"\x1b\[[0-9;]*m")
MAVEN_SUMMARY = re.compile(r"^\[(?:INFO|ERROR|WARNING)\]\s+Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+),"
                           r"\s*Skipped:\s*(\d+)\s*$", re.M)


def _executed_cases(log: Path, report: str | None) -> int | None:
    """How many cases a system-test log or report says ran. None when the text has no count."""
    return case_counts(log, report).get("total") or None


def rerun(record: str, repo: str) -> Result:
    """Run a recorded command again. A different JDK never overwrites a passing record."""
    before = _started_at(record)
    return _says_not_started(record, before, _rerun(record, repo))


def _rerun(record: str, repo: str) -> Result:
    path = Path(record)
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Result.not_run("run", f"cannot read record: {e}")
    command = rec.get("command") or ""
    import shlex
    argv = rec.get("argv") if isinstance(rec.get("argv"), list) and rec.get("argv") else shlex.split(command, posix=os.name != "nt")
    if not argv:
        return Result.not_run("run", f"{path.name} has no command")
    recorded_home = str((rec.get("env_values") or {}).get("JAVA_HOME") or "")
    env = None
    if recorded_home:
        if not Path(recorded_home).is_dir():
            return Result.not_run("run", f"recorded JAVA_HOME {recorded_home} is gone; {path.name} was not overwritten")
        env = [f"JAVA_HOME={recorded_home}"]
    elif rec.get("exit_code") == 0 and rec.get("java_version"):
        now = clip.java_version()
        if now and now != rec["java_version"]:
            alt = path.with_name(path.stem + ".rerun.json")
            one = capture(repo, str(alt), argv, rec.get("report"), rec.get("cwd"), env,
                          role=rec.get("role"), kind=rec.get("kind"))
            one.summary = ""
            one.add("EVD-009", BLOCK,
                    f"JDK changed ({rec['java_version']} -> {now}); kept {path.name}, wrote {alt.name}")
            return one.finish()
    return capture(repo, str(path), argv, rec.get("report"), rec.get("cwd"), env,
                   role=rec.get("role"), kind=rec.get("kind"))


def show(record: str) -> Result:
    """One screen for a run record: exit, and every PASS/FAIL line kept in checks or the log."""
    res = Result("show", inputs={"record": record})
    path = Path(record)
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Result.not_run("show", str(e))
    checks = list(rec.get("checks") or [])
    if not checks and rec.get("log"):
        checks = _checks(Path(rec["log"]))
    res.add("SHW-001", INFO, f"exit {rec.get('exit_code', '?')} command {rec.get('command', '')}")
    if not checks:
        res.add("SHW-002", INFO, "no PASS/FAIL lines in this record")
    for row in checks:
        res.add("SHW-002", INFO, f"{row.get('status')} {row.get('name')}")
    changed = rec.get("changed_since_previous_run") or []
    if changed:
        res.add("SHW-003", INFO, "changed since previous run: " + ", ".join(changed))
    return res.finish()


_TREES: dict[tuple[str, str, str], str] = {}


def _tree_now(repo: str) -> str:
    """B215: the git tree of the working state. A clean checkout is HEAD's tree (cheap); otherwise it is built once
    per HEAD and uncommitted state, as several records are checked in one gates refresh."""
    from .gitio import git, top
    try:
        root = str(top(repo))
        dirty = dirty_paths(repo)
        if not dirty and not git(root, "ls-files", "--others", "--exclude-standard").strip():
            return git(root, "rev-parse", "HEAD^{tree}").strip()
        key = (root, head(repo), worktree_digest(repo))
    except RuntimeError:
        return ""
    if key not in _TREES:
        _TREES[key] = worktree_tree(repo)
    return _TREES[key]


def run(record: str, repo: str) -> Result:
    res = Result("evidence", inputs={"record": record, "repo": repo})
    try:
        rec = json.loads(Path(record).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Result.not_run("evidence", f"cannot read record: {e}")
    if not rec.get("kind"):
        rec["kind"] = kind_from_name(record)
    missing = [k for k in REQUIRED if rec.get(k) in (None, "")]
    if missing:
        res.add("EVD-001", BLOCK, f"record misses {', '.join(missing)} (produce it with `adlc run`)")
    swapped = [str(p) for p in (rec.get("switched_paths") or [])]
    if swapped:
        left = _not_restored(rec, repo, swapped)
        bad = [p for p in swapped if "src" in p.split("/")[:-1]]
        if left or bad:
            where = "its staged content at the run's start" if rec.get("switched_index") else "HEAD"
            res.add("EVD-025", BLOCK, f"a file the run switched is not back at {where}: " + ", ".join(left or bad),
                    remediation="switch it back (for the rig gateway: run-local-stack.sh gateway 8086), so the tree "
                                "matches what is delivered, then check again; if the branch's own change to it is "
                                "unstaged, stage it (git add) and re-run")
        else:
            res.add("EVD-025", INFO, "switched for the run, restored now: " + ", ".join(swapped))
    try:
        stale = ""
        if rec.get("commit") and rec["commit"] != head(repo):
            stale = f"recorded at {rec['commit'][:10]}, HEAD is {head(repo)[:10]}: re-run on HEAD"
        elif rec.get("worktree_digest") and rec["worktree_digest"] != worktree_digest(repo, swapped):
            stale = "uncommitted changes differ from what was tested: re-run"
        if stale and rec.get("tree") and not swapped and _tree_now(repo) == rec["tree"]:
            # B215: committing the tested files changes the commit, not what was tested. ARCH-REVIEW-FIXES re-ran the
            # build, 4,414 unit tests, the component tests and both API rigs (~45 min) after a commit of the same files.
            res.add("EVD-026", INFO, f"still valid: the files are the ones tested at {rec['commit'][:10]} "
                                     f"(tree {rec['tree'][:10]}); only the commit is new")
        elif stale:
            unaffected, why, hits = scope_changes(rec, repo)
            if unaffected:
                res.add("EVD-019", INFO, f"still valid: {why} since the run ({', '.join(unaffected[:5])}"
                                         f"{', …' if len(unaffected) > 5 else ''})")
            else:
                if hits:      # I140: say which changed file made it stale
                    stale += f" (changed inputs: {', '.join(hits[:5])}{', …' if len(hits) > 5 else ''})"
                res.add("EVD-002", BLOCK, stale)
        if rec.get("exclude_digest") and rec["exclude_digest"] != _exclude_digest(repo):
            res.add("EVD-010", WARN, "exclude rules changed after the run (.gitignore, .git/info/exclude, or .git/config)")
    except RuntimeError as e:
        return Result.not_run("evidence", str(e))
    if rec.get("exit_code") not in (None, 0):
        if rec.get("role") == "baseline":
            res.add("EVD-003", INFO, f"baseline exit code {rec['exit_code']}")
        else:
            res.add("EVD-003", BLOCK, f"exit code {rec['exit_code']}")
    if rec.get("stopped"):
        res.add("EVD-005", BLOCK, f"the run was stopped: {rec['stopped']}")
    for key in ("log", "report"):
        kept = key == "report" and any(Path(k).exists() for k in rec.get("reports") or [])
        if rec.get(key) and not Path(rec[key]).exists() and not kept:
            res.add("EVD-004", BLOCK, f"{key} {rec[key]} does not exist")
    recorded = rec.get("log_sha256")
    log_path = rec.get("log")
    if recorded and log_path and Path(log_path).is_file():
        try:
            actual = log_sha256(Path(log_path))
        except OSError as e:
            res.add("EVD-024", BLOCK, f"cannot hash the log to check log_sha256: {e}", path=str(log_path))
        else:
            if actual != recorded:
                res.add("EVD-024", BLOCK, "log_sha256 does not match the log bytes: the record is not this run",
                        path=str(log_path), remediation="adlc run writes the hash; do not edit the record or the log")
    return res.finish()
