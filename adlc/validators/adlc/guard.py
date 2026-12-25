"""Platform-enforced rails: block shipping actions unless the task gates already pass.

  GRD-001  commit / push / PR with no active ADLC Framework task
  GRD-002  always-denied action (force-push, hard reset, stash, branch delete, merge, production)
  GRD-003  commit / push / PR before the matching workflow state and gates
  GRD-004  write outside scope.approved_paths (and no scope_change grant)
  GRD-005  git commit without -s / --signoff
  GRD-006  --no-verify (skipping git hooks)
  GRD-007  raw dump of a log/report, or a test suite not run through `adlc run`
  GRD-008  Read of a dump file or a file over read_max_bytes
  GRD-009  `gh pr create` / `gh pr edit --title|--body` whose title does not start with the task's tracker key
           (`<KEY>: summary`) or whose body does not link the ticket (URL or key)
  GRD-024  git commit whose subject does not start with the task's tracker key (`<KEY>: <summary>`)
  GRD-010  git commit whose message carries a `Co-authored-by:` trailer (DCO-003 checks the commits themselves)
  GRD-011  after a shell call, git status shows a path outside scope.approved_paths
  GRD-012  after a shell call, git status shows a sensitive path
  GRD-013  the task manifest checksum does not match the file
  GRD-014  packet submit from the orchestrator (only a specialist subagent may submit its packet)
  GRD-015  a specialist packet written by anything other than the subagent
  GRD-016  the orchestrator edits src or tests in place with sed (sed -i, or a redirect into src/test)
  GRD-017  a command sets ADLC_SUBAGENT or ADLC_REVIEWER itself (only the hook marks a subagent's call)
  GRD-018  a command removes the hook's mark (env -u / unset / Remove-Item env: / = $null on ADLC_SUBAGENT or
           ADLC_REVIEWER, or env -i before adlc): a subagent's call would pass as the main session's
  GRD-019  a task evidence record (.adlc-work/tasks/<id>/evidence/*.json) written by hand: Write/Edit, or a shell
           redirect / tee / Out-File / Set-Content from anything but adlc (records come from `adlc run`)
  GRD-020  a task session writes into ADLC Framework itself (Write/Edit, redirect, tee, sed -i, cp/mv); the session that
           works in the ADLC Framework checkout is not a task session for it
  GRD-021  the adversarial twin writes product code or an existing test
  GRD-022  a write to a file that exists on the base branch and matches .adlc/module.yaml frozen
  GRD-024  a source change before IMPLEMENTATION (Write/Edit, or after a shell call); test design states may change tests (B229)
  GRD-023  an existing test changes (Write/Edit, or a shell script) in a refactor, consolidation or review-round task with no test_change naming it (B222)

The Cursor / Claude adapter runs this from a platform hook so the model cannot skip
`adlc manifest` and still commit. Exit 0 PASS, 1 FAIL, 2 NOT_RUN.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

from .change_scope import SENSITIVE, _match
from .manifest import CORE, _approval_live, check, commit_subject_problem, pr_body_problem, pr_title_problem, transition
from .result import BLOCK, Result
from .workspace import TERMINAL_OUTCOMES, TERMINAL_STATES, active_manifest, tasks_root

TASKS = CORE / "tasks"
TERMINAL = TERMINAL_STATES
COMMIT_STATES = {"QUALITY_GATE", "COMMIT_PR"}
PUSH_STATES = {"COMMIT_PR", "PR_CLOSEOUT"}
ALWAYS_ALLOW_WRITE_PREFIXES = (
    str(CORE / "tasks").replace("\\", "/").lower() + "/",
)

DENY_RULE = {
    "deny_hooks": ("GRD-006", "--no-verify is refused: git hooks and ADLC Framework gates must run"),
    "deny_force": ("GRD-002", "force-push is disabled in this version"),
    "deny_destructive": ("GRD-002", "hard reset / git clean -f is refused: never discard foreign or uncommitted work"),
    "deny_stash": ("GRD-002", "git stash is refused: never stash another person's uncommitted work"),
    "deny_delete": ("GRD-002", "deleting branches is disabled in this version"),
    "deny_merge": ("GRD-002", "merging the PR is a human action; the agent does not merge"),
    "deny_prod": ("GRD-002", "production deploy is disabled in this version"),
    "deny_dump": ("GRD-007", "do not cat/type a log or report: use `adlc clip --file <log>`"),
    "deny_raw_suite": ("GRD-007", "run builds/tests through `adlc run --repo <dir> --out <record> -- <command>`"),
    "deny_os": ("GRD-002", "OS-level changes (subst, setx, mklink, net use, ExecutionPolicy Bypass) need the user to run them"),
    "deny_rm": ("GRD-002", "rm -rf outside a temp or scratch folder is refused: use git rm -r for tracked files and show git clean -n to the user"),
    "deny_exclude": ("GRD-004", "editing .gitignore, .git/info/exclude or .git/config changes what evidence and scans see"),
    "deny_manifest": ("GRD-004", "task-manifest.json is written only by adlc commands, not by a shell redirect or script"),
    "deny_tail_null": ("GRD-023", "`tail -f /dev/null` never exits and leaks a process per call on Git Bash: wait with "
                                  "`adlc wait --file <log> --until <regex> --timeout <s>`"),
}

# These stay denied when ADLC=off. Ordinary edits still follow the session switch.
HARD_STOPS = frozenset({
    "deny_hooks", "deny_force", "deny_destructive", "deny_stash", "deny_delete", "deny_merge", "deny_prod",
})
# B195: a key followed by a literal value. A value read from a variable or a command (`$T`, `$(tok)`, `${X}`), a
# `<placeholder>` or a `***` mask is no secret in the command, so it is not one.
_SECRET_PRINT = re.compile(
    r"""(?i)\b(api[_-]?key|password|secret|token|authorization)\b\s*['"]?\s*[:=]\s*['"]?"""
    r"""(?!\s|\$|<|\*{3}|['"]|$|(?:bearer|basic)\s+(?:\$|<))"""
)
# B195: in text that `cat`/`tee` writes to a file (a report, a script), only a line shaped like a setting counts:
# `password=x`, `db.password: x`, `- token: x` at the start of a line. Prose such as "the callback secret: value not
# read" is a sentence, not a credential (implementation-review-11 was refused twice for it).
_SECRET_SETTING = re.compile(
    r"""(?im)^[ \t]*(?:-[ \t]+)?(?:export[ \t]+)?["']?[\w.\[\]-]*(api[_-]?key|password|passwd|secret|token)"""
    r"""[\w.\[\]-]*["']?[ \t]*[:=][ \t]*["']?(?![ \t]|\$|<|\*{3}|["']|$)\S"""
)
_COMMIT_MSG = re.compile(
    r"""(?i)((?:-m|--message)\s+)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\S+)"""
)

READ_MAX_BYTES = 131072
DUMP_NAME = re.compile(r"(?i)(\.log$|full-report|error-report|surefire-reports|testng-results|jacoco\.xml)")
RAW_SUITE = re.compile(
    r"(^|[\s;&|])((mvn|mvnw)(\.cmd)?\b.*\b(test|verify|install)\b|"
    r"npm(\.cmd)?\s+t(est)?\b|pytest\b|gradlew?(\.bat)?\s+test\b)",
    re.I,
)
# I112: `read -t 5 < <(tail -f /dev/null)` as a sleep. Each call leaves `tail -f /dev/null` running on Git Bash.
TAIL_NULL = re.compile(r"\btail(\.exe)?\s+(?:-\S+\s+)*?(-[a-z]*f[a-z]*|--follow\S*)\s+(?:-\S+\s+)*/dev/null\b")

# B181: a deploy is a helm/kubectl command that changes a cluster (install, upgrade, apply, ...), read from the code
# outside quotes, so neither a commit message nor `helm template -f values-live.yaml` is one. The environment word is
# read with its quotes, so `--kube-context "prod"` is refused too (it slipped through when quotes were dropped).
PROD_DEPLOY = re.compile(r"(^|[;&|(]|\s)(helm|kubectl)(\.exe)?\s+(?:\S+\s+)*?(install|upgrade|apply|create|delete|"
                         r"rollout|replace|patch|scale|set|uninstall|rollback|edit|annotate|label)\b")

DUMP_CMD = re.compile(
    r"(^|[\s;&|])(cat|type|less|more|get-content|gc)(\.exe)?\s+",
    re.I,
)


def find_active_manifest(tasks_dir: Path | None = None, cwd: str | None = None) -> Path | None:
    return active_manifest(tasks_dir, cwd)[0]


def _name_task(res: Result, manifest_path: str | None) -> Result:
    """Every deny says which task it was judged against."""
    if manifest_path:
        task = Path(manifest_path).parent.name
        for f in res.findings:
            if f.severity == BLOCK and not f.approved_by:
                f.message += f" [active task {task}; switch: adlc task activate --id <id>]"
    return res


def _scratch(path: str, cwd: str | None) -> bool:
    """A session scratchpad or temp file: not the repository, so not under scope.approved_paths. A checkout that happens
    to live in a temp folder (it has a git top, or it is the session's folder) stays guarded."""
    roots = {tempfile.gettempdir(), os.environ.get("TEMP", ""), os.environ.get("TMP", ""), os.environ.get("TMPDIR", "")}
    if os.name != "nt":
        roots.add("/tmp")
    p = Path(path)
    if not p.is_absolute():
        return False                                  # relative paths are the session's own folder
    forms = {p, p.resolve()}
    bases = {f for r in roots if r for f in (Path(r), Path(r).resolve())}
    if not any(f.is_relative_to(b) for f in forms for b in bases):
        return False
    if cwd and any(f.is_relative_to(Path(cwd).resolve()) or f.is_relative_to(Path(cwd)) for f in forms):
        return False
    start = p.parent
    while not start.is_dir() and start != start.parent:
        start = start.parent
    return _git_top(start) is None


def _adlc_wrapped(low: str) -> bool:
    return bool(re.search(r"adlc(\.py)?(\s+\S+){0,8}\s+(run|clip)\b", low))


NESTED_SHELL = re.compile(r"(^|[\s;&|])(bash|sh|zsh|pwsh|powershell|cmd)(\.exe)?\s+(-\w*c|/c|-command)\b|\beval\b"
                          # B116: a heredoc fed to a shell is code (`bash <<'E'` ... `rm -rf src` ... `E`)
                          r"|(^|[\s;&|(])(bash|sh|zsh)(\.exe)?(\s+-\w+)*\s*<<", re.I)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", re.S)
QUOTED = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*\"""")


def _code_only(text: str) -> str:
    """The command without quoted arguments and heredoc bodies, so a note or a message that mentions `git commit` or
    `push --force` is not mistaken for one. A nested shell (`bash -c "..."`, eval) keeps its text: that is code."""
    if NESTED_SHELL.search(text):
        return text
    return QUOTED.sub("''", HEREDOC.sub(lambda m: "<<" + m.group(2), text))


def _segments(command: str) -> list[str]:
    """Split on `;`, `&&` and `||` outside quotes. A deny in one part must not come from another part."""
    parts, buf, quote = [], [], None
    i, s = 0, command
    while i < len(s):
        c = s[i]
        if quote:
            buf.append(c)
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            buf.append(c)
            i += 1
            continue
        if s.startswith("&&", i) or s.startswith("||", i):
            parts.append("".join(buf))
            buf, i = [], i + 2
            continue
        if c == ";":
            parts.append("".join(buf))
            buf, i = [], i + 1
            continue
        buf.append(c)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


# B103: the command word, not any `.net` in a URL or host name (`mosip.atlassian.net` was refused as `net use`).
OS_CMD = re.compile(r"(?<![\w.\-/\\:@])(?:subst|setx|mklink)(?:\.exe)?(?=\s|$)"
                    r"|(?<![\w.\-/\\:@])net(?:\.exe)?\s+(?:use|user|localgroup|group|share|session|start|stop|accounts|"
                    r"config|time|view|file|pause|continue)\b")


IGNORE_FILE = r"""["']?[^\s;|&"']*(?:\.git/info/exclude|\.git/config|\.gitignore)\b"""


def _writes_ignore(low: str) -> bool:
    """B218: an edit of an ignore file is a write whose target is that file, in the same command segment. A grep of
    .gitignore with `2>/dev/null`, or a check-ignore next to a redirect to a scratch file, is a read."""
    for seg in re.split(r"&&|\|\||;|\n", low):
        if re.search(r"(?<![0-9&])>>?\s*" + IGNORE_FILE, seg) or re.search(r"(?<=\s)[12]?>>?\s*" + IGNORE_FILE, seg):
            return True
        if re.search(r"\btee\b(\s+-\S+)*\s+" + IGNORE_FILE, seg):
            return True
        if re.search(r"\bsed\s+(-[a-z]*\s+)*-[a-z]*i", seg) and re.search(IGNORE_FILE, seg):
            return True
        if re.search(r"\b(set-content|add-content|out-file)\b", seg) and re.search(IGNORE_FILE, seg):
            return True
        if re.search(r"\b(cp|mv|copy-item|move-item)\b", seg) and re.search(r"\s" + IGNORE_FILE + r"\s*$", seg.strip() + " "):
            return True
    return False


def classify_shell(command: str) -> str:
    """Map a shell command to a guard action: deny_*, commit, push, pr, other."""
    text = (command or "").strip()
    if not text:
        return "other"
    parts = _segments(_drop_data_heredocs(text))      # a `;` in packet text must not split it from its `cat` (B99)
    if len(parts) > 1:
        rank = ("deny_hooks", "deny_force", "deny_destructive", "deny_delete", "deny_stash", "deny_merge",
                "deny_prod", "deny_os", "deny_rm", "deny_exclude", "deny_manifest", "deny_tail_null", "deny_dump", "deny_raw_suite",
                "commit", "push", "pr", "pr_edit", "other")
        found = {_classify_one(part, text) for part in parts}
        return next(name for name in rank if name in found)
    return _classify_one(text)


# A write to the manifest: open() in a write/append mode, write/dump calls, redirects, tee, sed -i, PowerShell writers.
# A plain open() or json.load() is a read and is allowed (B74).
MANIFEST_WRITE = (r"(open\s*\([^)]*['\"][rb]*[wax+][a-z+]*['\"]|\.write\s*\(|write_text\s*\(|write_bytes\s*\("
                  r"|json\.dump\s*\(|sed\s+-[a-z]*i|writealltext|writealllines|writeallbytes)")
# B133: a redirect / tee / PowerShell writer counts only when its target is the manifest or a variable (could be it).
# `adlc regression --manifest <m> --out <e> > scratch/reg.out` writes the scratchpad, not the manifest.
REDIRECT_TARGET = re.compile(r"(?:>>|(?:^|(?<=[\s;(]))>|\btee(?:\s+-a)?|set-content|add-content|out-file)\s*"
                             r"(?:-(?:literal)?(?:file)?path\s+)?['\"]?([^\s'\";|&)]+)")


def _target_may_be_manifest(target: str, raw: str) -> bool:
    """B213: `> $D/tin.txt` names tin.txt, never the manifest, whatever $D is; only a bare variable (`$M`, `${M}`,
    `%M%`) may hold the manifest path, and not when the command itself sets it to something else. ARCH-REVIEW-FIXES
    was refused `adlc test-integrity --manifest <m> ... > $D/tin.txt` and re-ran without --manifest, losing the 47
    approved test changes."""
    if "task-manifest.json" in target:
        return True
    if not target.startswith(("$", "%")):
        return False
    bare = re.fullmatch(r"\$\{?(\w+)\}?|%(\w+)%", target)
    if not bare:
        return False
    name = bare.group(1) or bare.group(2)
    set_to = re.findall(rf"(?:^|[\s;&(])(?:export\s+|set\s+)?{name}=(['\"]?)([^\s'\";&|]*)\1", raw)
    return not set_to or any("task-manifest" in v for _, v in set_to)


def _one_line_writes_manifest(raw: str) -> bool:
    """B238: `sed -i … HANDOFF.md` and, on the next line, `adlc manifest <m> --to DESIGN --apply` were one segment, so
    the sed counted as a manifest edit. Lines of plain shell are checked one by one; an `adlc` line names the manifest
    without writing it. Code fed by heredoc, or a quote left open across lines (`python -c "…"`), stays whole: its
    write and the manifest path may be on different lines."""
    lines = [l for l in raw.split("\n") if l.strip()]
    if len(lines) < 2 or HEREDOC_OPEN.search(raw) or any((l.count('"') % 2) or (l.count("'") % 2) for l in lines):
        return True
    held = {m.group(1) for m in re.finditer(r"(?:^|[\s;])\$?([a-z_][a-z0-9_]*)\s*=\s*\S*task-manifest\.json", raw)}
    for line in lines:
        if re.match(r"^\s*(\S*[/\\])?adlc(\.cmd|\.exe)?\b|^\s*python3?(\.exe)?\s+-m\s+adlc\b", line):
            continue
        if held and _writes_manifest(line) and any(re.search(r"\$\{?" + v + r"\b", line) for v in held):
            return True                                # `sed -i … $M` with M set to the manifest on an earlier line
        if "task-manifest.json" in line and _writes_manifest(line):
            return True
        if _writes_manifest(line) and any(_target_may_be_manifest(t, raw) for t in REDIRECT_TARGET.findall(line)):
            return True                                # `> $M` with M set to the manifest on an earlier line
    return False


def _writes_manifest(raw: str) -> bool:
    if re.search(MANIFEST_WRITE, raw):
        return True
    return any(_target_may_be_manifest(t, raw) for t in REDIRECT_TARGET.findall(raw))


HEREDOC_OPEN = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _drop_data_heredocs(text: str) -> str:
    """The body of a heredoc fed to `cat` or `tee` is text being written, not a command (B99): a packet that mentions
    task-manifest.json is not a manifest write. The line that opens it stays, so its own redirect target is still read.
    A heredoc fed to python, node, a shell or anything else is code and is kept."""
    return _split_data_heredocs(text)[0]


def _split_data_heredocs(text: str) -> tuple[str, str]:
    """`_drop_data_heredocs`, plus the dropped bodies (B195: they are still read for setting-shaped secrets)."""
    lines, out, bodies, i = text.splitlines(), [], [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        m = HEREDOC_OPEN.search(line)
        # B116: the command that takes the heredoc is the last one on its line (`cd x && S=y; cat > f <<'E'`)
        head = re.split(r"&&|\|\||;|\|", line[:m.start()])[-1].strip().lower() if m else ""
        if m and re.match(r"^(\S*/)?(cat|tee)\b", head) and "task-manifest.json" not in line.lower():
            end = m.group(2)
            j = i + 1
            while j < len(lines) and lines[j].strip() != end:
                bodies.append(lines[j])
                j += 1
            if j < len(lines):
                out.append(lines[j])
            i = j + 1
            continue
        i += 1
    return "\n".join(out), "\n".join(bodies)


SCRATCH_DIR = re.compile(r"(^|[/\\])(tmp|temp|scratchpad)([/\\]|$)", re.I)


def _rm_only_scratch(text: str, context: str = "") -> bool:
    """B111: `rm -rf` / `Remove-Item -Recurse -Force` whose every target is under a temp or scratch folder is allowed.

    Simple `NAME=value` / `$NAME = value` assignments in the same command are expanded first, so
    `S="$TMP/x"; rm -rf "$S/run"` is judged by where it points. Anything unresolved, relative, wildcarded or outside a
    temp folder stays refused."""
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in ("TMP", "TEMP", "TMPDIR")}
    # the whole command: classify_shell checks `S=...; rm -rf "$S/x"` part by part (B111 follow-up)
    for name, val in re.findall(r"(?:^|[\s;&|])\$?([A-Za-z_]\w*)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s;&|]+)",
                                (context or "") + "\n" + text):
        env[name.upper()] = val.strip("\"'")

    def expand(v: str) -> str:
        return re.sub(r"\$\{?(?:env:)?([A-Za-z_]\w*)\}?", lambda m: env.get(m.group(1).upper(), m.group(0)), v)

    targets = []
    for seg in re.split(r"&&|\|\||;|\|", text):
        words = re.findall(r"\"[^\"]*\"|'[^']*'|\S+", seg)
        if words and words[0].lower() in ("rm", "rm.exe", "remove-item"):
            targets += [w.strip("\"'") for w in words[1:] if not w.startswith("-")]
    if not targets:
        return False
    for t in targets:
        t = expand(expand(t)).replace("\\", "/")
        if "$" in t or "*" in t or ".." in t or not SCRATCH_DIR.search(t):
            return False
        if not (t.startswith("/") or re.match(r"^[A-Za-z]:/", t)):
            return False
    return True


# B128: a subagent read the hook's mark as an anomaly and ran adlc with `env -u ADLC_SUBAGENT ...`
UNMARK = re.compile(r"(?i)(\benv\b[^\n;&|]*\s-u\s*ADLC_(SUBAGENT|REVIEWER)\b|\bunset\b[^\n;&|]*\bADLC_"
                    r"(SUBAGENT|REVIEWER)\b|remove-item\s+(-path\s+)?['\"]?env:\\?ADLC_(SUBAGENT|REVIEWER)\b|"
                    r"\$env:ADLC_(SUBAGENT|REVIEWER)\s*=\s*(\$null|''|\"\")|"
                    r"\benv\s+(-\w+\s+)*-i\b[^\n;&|]*\badlc\b)")
GIT_CALL = re.compile(r"(?:^|(?<=[\s;&|'\"(]))git(?:\.exe)?\s[^\n;&|]*")


def _git_calls(low: str) -> str:
    """B126: only the git invocations themselves, one per line. A later line's `mvn -f pom.xml clean install` is not a
    `git clean -f`; a segment can hold several newline-separated commands."""
    return "\n".join(m.group(0) for m in GIT_CALL.finditer(low))


def _rm_rf(low: str) -> bool:
    """`rm` with both a recursive and a force option. B192: the options are words of the rm command itself; before,
    any `-...r` and `-...f` in the line counted, so `git rm admin/admin-service/.../META-INF/MANIFEST.MF` (`-service`,
    `-inf`) and `git rm -f <file>` were refused as `rm -rf`. `git rm` removes tracked files only, which HEAD still
    holds, and is the way the deny message itself points to."""
    for seg in re.split(r"[;&|\n]+", low):
        words = [w.strip("\"'`()") for w in seg.split()]
        at = next((i for i, w in enumerate(words) if w in ("rm", "rm.exe", "/bin/rm", "/usr/bin/rm")
                   and "git" not in words[:i]), None)      # `git [-C dir] rm` is git; `bash -c "rm -rf x"` is not
        if at is None:
            continue
        opts = [w for w in words[at + 1:] if w.startswith("-") and not w.startswith("--")]
        longs = [w for w in words[at + 1:] if w.startswith("--")]
        recursive = any("r" in w[1:] for w in opts) or "--recursive" in longs
        force = any("f" in w[1:] for w in opts) or "--force" in longs
        if recursive and force:
            return True
    return False


def _classify_one(text: str, context: str = "") -> str:
    raw = _drop_data_heredocs(text).lower()
    if "task-manifest.json" in raw and _writes_manifest(raw) and _one_line_writes_manifest(raw):
        return "deny_manifest"
    low = _code_only(text).lower()
    if re.search(r"(^|[\s;&|])(python(\.exe)?\s+-m\s+)?adlc(\.py)?\s+(change-scope|test-integrity)\b", low):
        return "other"
    if re.search(r"(^|\s)--no-verify(\s|$)", low):
        return "deny_hooks"
    git = bool(re.search(r"(^|[\s;&|'\"(|])git(\.exe)?\s", low + " ") or low.startswith("git ") or low.startswith("git.exe "))
    calls = [c for c in _git_calls(low).split("\n") if c] if git else []
    for c in calls:            # B126: each check reads one git invocation, not the whole segment
        if re.search(r"\bpush\b", c) and re.search(r"(^|\s)(-f|--force|--force-with-lease)(=\S*)?(\s|$|['\");])", c):
            return "deny_force"
        if re.search(r"\breset\b", c) and re.search(r"--hard", c):
            return "deny_destructive"
        if re.search(r"\bclean\b", c) and re.search(r"(^|\s)-[a-z]*f", c):
            return "deny_destructive"
        # B120: `git stash list` / `git stash show` only read; every other stash form (bare, push, save, pop, apply,
        # drop, clear, branch, create, store) changes someone's work and stays refused.
        if re.search(r"\bstash\b", c) and not re.search(r"\bstash\s+(list|show)\b", c):
            return "deny_stash"
        if re.search(r"\bbranch\b", c) and re.search(r"(^|\s)-[dD]\b", c):
            return "deny_delete"
    if re.search(r"\bgh(\.exe)?\s+pr\s+merge\b", low):
        return "deny_merge"
    if TAIL_NULL.search(raw):
        return "deny_tail_null"
    if PROD_DEPLOY.search(low) and re.search(r"\b(prod|production|live)\b", raw):
        return "deny_prod"
    if not _adlc_wrapped(low):
        if DUMP_CMD.search(low) and DUMP_NAME.search(low):
            return "deny_dump"
        if RAW_SUITE.search(low):
            return "deny_raw_suite"
    if OS_CMD.search(low) or ("executionpolicy" in low and "bypass" in low):
        return "deny_os"
    if (_rm_rf(low) or (re.search(r"\bremove-item\b", low) and "recurse" in low and "force" in low)) \
            and not _rm_only_scratch(text, context):
        return "deny_rm"
    if _writes_ignore(low):
        return "deny_exclude"
    if git and re.search(r"\bcommit\b", low):
        return "commit"
    if git and re.search(r"\bpush\b", low):
        return "push"
    if re.search(r"\bgh(\.exe)?\s+pr\s+create\b", low):
        return "pr"
    if re.search(r"\bgh(\.exe)?\s+pr\s+edit\b", low) and (pr_title(text) is not None or _has_body(text)):
        return "pr_edit"
    return "other"


def _flag(command: str, long: str, short: str) -> str | None:
    """The value of `--long v`, `--long=v` or `-s v` in a gh command, or None when absent."""
    try:
        toks = shlex.split(command, posix=True)
    except ValueError:
        toks = command.split()
    for i, tok in enumerate(toks):
        if tok in (long, short) and i + 1 < len(toks):
            return toks[i + 1]
        if tok.startswith(long + "="):
            return tok.split("=", 1)[1]
    return None


def pr_title(command: str) -> str | None:
    return _flag(command, "--title", "-t")


def _has_body(command: str) -> bool:
    return _flag(command, "--body", "-b") is not None or _flag(command, "--body-file", "-F") is not None


def pr_body(command: str) -> str | None:
    """--body text, or the contents of --body-file (a file the hook can read; `-` / stdin cannot be checked)."""
    body = _flag(command, "--body", "-b")
    if body is not None:
        return body
    path = _flag(command, "--body-file", "-F")
    if path is None or path == "-":
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


_COMMIT_AT = re.compile(r"(?i)\bgit(?:\.exe)?['\"]?\s[^\n;|&]*?\bcommit(?=\s|$)")
_MSG_FLAG = re.compile(r"""(?:^|\s)(?:-[a-zA-Z]*m|--message)(?:\s+|=|(?=["'$@]))""")
_FILE_FLAG = re.compile(r"(?:^|\s)(?:-[a-zA-Z]*F|--file)(?:\s+|=)")
_KEEPS_MSG = re.compile(r"(?:^|\s)(?:--no-edit|--fixup|--squash|-C|--reuse-message)(?=[\s=]|$)")
_HEREDOC_OPEN = re.compile(r"""<<-?\s*\\?(['"]?)\w+\1[^\n]*\n""")
_CAT_HEREDOC = re.compile(r"""["']?\$\(\s*cat\s+<<-?\s*\\?(['"]?)\w+\1[^\n]*\n""")


def commit_subject(command: str) -> str | None:
    """The subject of the first `git commit` in the command, or None when it cannot be read from the command."""
    at = _COMMIT_AT.search(command)
    tail = command[at.end():] if at else command
    msg, file = _MSG_FLAG.search(tail), _FILE_FLAG.search(tail)
    if file and (not msg or file.start() < msg.start()):
        rest = tail[file.end():]
        if re.match(r"-(?:\s|$)", rest):
            doc = _HEREDOC_OPEN.search(rest)
            return _first_line(rest[doc.end():]) if doc else None
        name = re.match(r"""(?:"([^"]+)"|'([^']+)'|(\S+))""", rest)
        path = next((g for g in name.groups() if g), "") if name else ""
        if os.name == "nt":                                # Git Bash writes /d/x for d:/x
            path = re.sub(r"^/([a-zA-Z])/", r"\1:/", path)
        try:
            return _first_line(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            return None
    if not msg:
        return None
    rest = tail[msg.end():]
    opened = _CAT_HEREDOC.match(rest) or re.match(r"""@["']\r?\n""", rest)
    if opened:
        return _first_line(rest[opened.end():])
    quoted = re.match(r"""\$?(["'])""", rest)
    if quoted:
        body = rest[quoted.end():]
        end = re.search(r"(?<!\\)" + quoted.group(1), body)
        return _first_line(body[:end.start()] if end else body)
    return rest.split(None, 1)[0] if rest.split() else None


def _first_line(text: str) -> str | None:
    return next((line.strip() for line in text.splitlines() if line.strip()), None)


def commit_segment(command: str) -> str:
    """B233: the `git commit` part of a compound command. REVIEW-ROUND-3 ran `git commit -q -F msg.txt; ...; git status
    -sb`, and the `-sb` of git status counted as the commit's sign-off."""
    for part in re.split(r"&&|\|\||;|\||\n", command):
        words = part.split()
        if "git" in words and "commit" in words[words.index("git"):]:
            return part
    return command


def has_signoff(command: str) -> bool:
    command = commit_segment(command)
    if re.search(r"(^|\s)--signoff(\s|$)", command):
        return True
    if re.search(r"^Signed-off-by: .+<.+>", _message_file_text(command, os.environ.get("CLAUDE_PROJECT_DIR")), re.M):
        return True                       # the message file carries the sign-off line `-s` would add
    for tok in command.split():
        if tok in ("-s", "--signoff"):
            return True
        if tok.startswith("-") and not tok.startswith("--") and "s" in tok[1:]:
            return True
    return False


def _load(manifest_path: str) -> dict:
    return json.loads(Path(manifest_path).read_text(encoding="utf-8"))


def _need_task(res: Result, manifest_path: str | None, action: str) -> dict | None:
    if not manifest_path:
        res.add("GRD-001", BLOCK, f"{action} needs an active ADLC Framework task (<task workspace>/<id>/task-manifest.json: {tasks_root()})",
                remediation="INTAKE: create the manifest first, or set ADLC_TASK_MANIFEST")
        return None
    try:
        return _load(manifest_path)
    except (OSError, json.JSONDecodeError) as e:
        res.add("GRD-001", BLOCK, f"cannot read task manifest {manifest_path}: {e}")
        return None


# I60: commands that record a decision in a person's name. The main session may run them only through a permission
# prompt the person answers (Claude Code / Cursor "ask"); a subagent never; with prompts off, the person types them.
PERSON_DECISION = re.compile(
    r"(?:^|[\s;&|('\"])(?:\S*[/\\])?adlc(?:\.cmd|\.exe)?['\"]?\s+"
    r"|(?:^|[\s;&|('\"])python3?(?:\.exe)?\s+-m\s+adlc\s+")
_DECISION_VERBS = (
    (re.compile(r"^decide\b(?=.*\s--apply\b)", re.S), "decide --apply"),
    (re.compile(r"^approval\s+add\b"), "approval add"),
    (re.compile(r"^approval\s+remove\b"), "approval remove"),
    (re.compile(r"^approval\s+batch\b"), "approval batch"),
    (re.compile(r"^budget\s+set\b"), "budget set"),
    (re.compile(r"^tracker\s+(?:link|waive)\b"), "tracker link/waive"),
    (re.compile(r"^limitation\s+add\b"), "limitation add"),
    (re.compile(r"^regression-decision\b"), "regression-decision"),
    (re.compile(r"^decision\s+(?:add|reopen)\b"), "decision add/reopen"),
    (re.compile(r"^ac\s+amend\b"), "ac amend"),
    (re.compile(r"^round\s+close\b"), "round close"),
    (re.compile(r"^exclude\s+add\b"), "exclude add"),
)


_ANY_VERB = re.compile(r"(?:^|[\s'\"])(decide\s[^\n;|&]*--apply\b|approval\s+(?:add|remove|batch)\b|budget\s+set\b|tracker\s+(?:link|waive)\b"
                       r"|limitation\s+add\b|regression-decision\b|decision\s+(?:add|reopen)\b|ac\s+amend\b|round\s+close\b)")


_HELP = re.compile(r"(?:^|\s)(?:-h|--help)(?=\s|$)")


_ECHO_ARG = re.compile(r"""(?i)(\b(?:echo|printf|write-output|write-host)\b(?:\s+-\S+)*(?:\s+(?:"[^"]*"|'[^']*'))*\s+)("[^"]*"|'[^']*')""")


_GUARD_ARG = re.compile(r"""(?i)(\badlc(?:\.cmd|\.exe)?['"]?\s+guard\b(?:\s+--?[\w-]+(?:\s+[^\s'"-]\S*)?)*?\s+--(?:shell|write|read)\s+)("[^"]*"|'[^']*')""")


def _drop_guard_text(text: str) -> str:
    """B224: `adlc guard --shell '<line>'` checks a line without running it; its argument is text, not a decision."""
    def blank(m: re.Match) -> str:
        arg = m.group(2)
        if arg.startswith('"') and ("$(" in arg or "`" in arg):
            return m.group(0)
        return m.group(1) + "''"
    return _GUARD_ARG.sub(blank, text)


def _drop_echo_text(text: str) -> str:
    """B221: `echo "adlc approval add ..." > batch.txt` writes the person's lines to a file; it records nothing, and
    asking the person to allow it looked like recording approvals. A quoted echo/printf argument is text, unless it
    runs a command itself ($(...) or a backtick inside double quotes)."""
    if re.search(r"(?i)\|\s*(?:bash|sh|zsh|dash|pwsh|powershell|cmd|iex|invoke-expression|xargs|python3?)\b"
                 r"|\b(?:eval|source|invoke-expression|iex)\b|(^|\s)\.\s", text):
        return text                       # the echoed text is run: still the person's decision
    def blank(m: re.Match) -> str:
        arg = m.group(2)
        if arg.startswith('"') and ("$(" in arg or "`" in arg):
            return m.group(0)
        return m.group(1) + "''"
    for _ in range(20):
        new = _ECHO_ARG.sub(blank, text)
        if new == text:
            return text
        text = new
    return text


def person_decision(command: str) -> str:
    """The decision command this shell line runs (e.g. "decide --apply"), or "" when it records nothing for a person.

    A named launcher (`adlc`, `adlc.cmd`, `python -m adlc`) is matched first. A line that mentions adlc
    and runs the verb through a variable (PowerShell `& $c decide ... --apply`) counts as well: asking once too often
    costs the person a click, missing one records a decision nobody made.
    """
    text = _drop_guard_text(_drop_echo_text(_drop_data_heredocs(command or "")))
    if re.search(r"(?i)(^|[\s;&|'\"(|])git(\.exe)?\s", text) and re.search(r"(?i)\bcommit\b", text):
        text = _COMMIT_MSG.sub(r"\1''", text)             # a commit message is text, not a command
    for m in PERSON_DECISION.finditer(text):
        rest = text[m.end():].split("\n", 1)[0]
        rest = re.split(r"\s(?:&&|\|\||;|\|)\s", rest, maxsplit=1)[0]
        if _HELP.search(rest):
            continue                      # I77: `--help` records nothing; it needs no Allow
        for rx, label in _DECISION_VERBS:
            if rx.search(rest):
                return label
    if "adlc" in text.lower():
        m = _ANY_VERB.search(text)
        if m and _HELP.search(re.split(r"\s(?:&&|\|\||;|\|)\s|\n", text[m.start():], maxsplit=1)[0]):
            m = None
        if m:
            verb = m.group(1)
            for rx, label in _DECISION_VERBS:
                if rx.search(verb):
                    return label
    return ""


def hard_stop(command: str) -> Result | None:
    """A hard stop, or None when the command is an ordinary edit the session switch may allow."""
    action = classify_shell(command)
    if action in HARD_STOPS:
        rule, msg = DENY_RULE[action]
        res = Result("guard", inputs={"command": command, "action": action})
        res.add(rule, BLOCK, msg + " (stays denied when ADLC=off)")
        return res.finish()
    visible = command or ""
    if re.search(r"(?i)(^|[\s;&|'\"(|])git(\.exe)?\s", visible) and re.search(r"(?i)\bcommit\b", visible):
        visible = _COMMIT_MSG.sub(r"\1''", visible)
    code, written = _split_data_heredocs(visible)
    if _SECRET_PRINT.search(code) or _SECRET_SETTING.search(written):
        res = Result("guard", inputs={"command": command, "action": "secret"})
        res.add("GRD-002", BLOCK, "printing a secret is denied (stays denied when ADLC=off)")
        return res.finish()
    return None


def check_shell(command: str, manifest_path: str | None = None) -> Result:
    return _name_task(_check_shell(command, manifest_path), manifest_path)


def _check_shell(command: str, manifest_path: str | None = None) -> Result:
    res = Result("guard", inputs={"command": command, "manifest": manifest_path or ""})
    action = classify_shell(command)
    res.inputs["action"] = action
    if action.startswith("deny_"):
        rule, msg = DENY_RULE[action]
        res.add(rule, BLOCK, msg, evidence=command)
        return res.finish()
    into = _shell_writes_adlc(command) if manifest_path else ""
    if into:
        res.add("GRD-020", BLOCK, f"the command writes into ADLC Framework ({into}): a task session does not change the rules "
                "it is gated by", evidence=command,
                remediation="a false block: the person records an attributed gate exception; the ADLC Framework fix goes to "
                "its own PR (core/operating-prompt.md, ADLC Framework blockers)")
        return res.finish()
    hand = _hand_written_evidence(command)
    if hand:
        res.add("GRD-019", BLOCK, f"{hand} is a task evidence record: records come from `adlc run`, not a redirect",
                evidence=command,
                remediation="adlc run --repo <repo> --out <task>/evidence/<name>.json -- <the probe command>")
        return res.finish()
    if UNMARK.search(command):
        res.add("GRD-018", BLOCK, "the hook marks a subagent's calls with ADLC_SUBAGENT / ADLC_REVIEWER; "
                "removing them would make the call pass as the main session's", evidence=command,
                remediation="keep them: they are expected in a subagent's shell. Run the command as it is")
        return res.finish()
    if re.search(r"\bADLC_(SUBAGENT|REVIEWER)\s*=", command) and os.environ.get("ADLC_SUBAGENT") != "1":
        res.add("GRD-017", BLOCK, "only a subagent's own call carries ADLC_SUBAGENT; the main session does not set it",
                evidence=command, remediation="let the specialist subagent run the command; the hook marks its calls")
        return res.finish()
    if re.search(r"\bpacket\s+submit\b", command) and os.environ.get("ADLC_SUBAGENT") != "1":
        res.add("GRD-014", BLOCK, "packet submit is only allowed from a specialist subagent (ADLC_SUBAGENT=1)",
                evidence=command, remediation="the specialist runs `adlc packet submit`; the orchestrator prefetches packets/refs")
        return res.finish()
    if _sed_edits_source(command) and os.environ.get("ADLC_SUBAGENT") != "1":
        res.add("GRD-016", BLOCK, "the orchestrator does not edit src or tests with sed; a developer records code_refs "
                "and a later review covers the diff", evidence=command)
        return res.finish()
    from .taint import command_hit, corpus_for
    copied = command_hit(_drop_data_heredocs(command), corpus_for(manifest_path))
    if copied:
        res.add("TNT-001", BLOCK, f"the command copies untrusted text ({copied}): a ticket, log, or comment is data",
                evidence=command, remediation="type the command yourself; do not paste a payload from the ticket or the log")
        return res.finish()
    if re.search(r"\bgh(\.exe)?\s+issue\s+reopen\b", command):
        doc = _need_task(res, manifest_path, "ticket reopen")
        if doc is None:
            return res.finish()
        if not any(_approval_live(doc, a, "reopen_tracker_item") for a in doc.get("approvals") or []):
            res.add("GRD-017", BLOCK, "record approval reopen_tracker_item before reopening a ticket", evidence=command,
                    remediation="ask the person; on yes they run adlc approval add --for reopen_tracker_item --scope <key>")
            return res.finish()
    if re.search(r"\bgh\s+issue\s+(create|comment)\b", command):
        doc = _need_task(res, manifest_path, "tracker write")
        if doc is None:
            return res.finish()
        need = "tracker_comment" if re.search(r"\bcomment\b", command) else "create_tracker_item"
        if not any(a.get("action") == need for a in doc.get("approvals") or []):
            res.add("GRD-017", BLOCK, f"record approval {need} before this tracker write",
                    evidence=command, remediation="adlc tracker preview, then adlc approval add --for " + need)
            return res.finish()
    if action == "other":
        return res.finish()
    if action == "commit" and not has_signoff(command):
        res.add("GRD-005", BLOCK, "git commit must be signed off (`git commit -s`): DCO checks the human author, "
                "and the harness Co-authored-by reminder is not a sign-off", evidence=command)
        return res.finish()
    if action == "commit" and (re.search(r"co-authored-by:", command, re.I)
                               or re.search(r"co-authored-by:", _message_file_text(commit_segment(command), os.environ.get("CLAUDE_PROJECT_DIR")), re.I)):
        res.add("GRD-010", BLOCK, "an ADLC Framework commit must not carry a Co-authored-by trailer: DCO attributes the commit "
                "to the human author, so the harness attribution trailer is refused", evidence=command)
        return res.finish()
    if action == "pr_edit" and not manifest_path:
        return res.finish()                  # renaming a PR outside a task is not a shipping action
    doc = _need_task(res, manifest_path, action)
    if doc is None:
        return res.finish()
    state = doc.get("current_state")
    if action in ("pr", "pr_edit"):                  # an edit is checked only for the parts it changes
        title = pr_title(command)
        problems = [p for p in (
            pr_title_problem(doc, title) if action == "pr" or title is not None else "",
            pr_body_problem(doc, pr_body(command)) if action == "pr" or _has_body(command) else "") if p]
        for problem in problems:
            res.add("GRD-009", BLOCK, problem, evidence=command,
                    remediation="title `<KEY>: <summary>` (mosip/pre-registration#1089); body `Closes <ticket URL>` "
                                "(templates/pr-template.md) via --body or a readable --body-file")
        if problems or action == "pr_edit":
            return res.finish()
    if action == "commit":
        # a reused message is not in the command: BR-009 checks it before the push
        subject = commit_subject(command)
        problem = "" if subject is None and _KEEPS_MSG.search(command) else commit_subject_problem(doc, subject)
        if problem:
            res.add("GRD-024", BLOCK, problem, evidence=command,
                    remediation="git commit -s -m \"<KEY>: <summary>\"; -F needs a full path to a readable file")
        if state not in COMMIT_STATES:
            res.add("GRD-003", BLOCK, f"git commit is only allowed at QUALITY_GATE or COMMIT_PR, not {state}",
                    remediation="finish reviews, system tests and quality_gate; then adlc manifest --to COMMIT_PR")
            return res.finish()
        also = {_classify_one(p, command) for p in _segments(_drop_data_heredocs(command))} & {"push", "pr"}
        if also:                                     # the whole line was judged as a commit, so its push met no gate
            res.add("GRD-003", BLOCK, "commit and push / PR in one command: dco and branch_scope have to read the new "
                    "commit before it is pushed", evidence=command,
                    remediation="commit first; then `adlc manifest <m> --to PR_CLOSEOUT --apply` and push in the next command")
            return res.finish()
        gate = transition(manifest_path, "COMMIT_PR") if state == "QUALITY_GATE" else check(manifest_path)
        return _merge(res, gate, "commit refused until COMMIT_PR gates pass")
    if action in ("push", "pr"):
        if state not in PUSH_STATES:
            res.add("GRD-003", BLOCK, f"{action} is only allowed at COMMIT_PR or PR_CLOSEOUT, not {state}",
                    remediation="record approval push_and_pr and pass dco / branch_scope / change_scope")
            return res.finish()
        if state == "COMMIT_PR":
            return _merge(res, transition(manifest_path, "PR_CLOSEOUT"), "push/PR refused until COMMIT_PR->PR_CLOSEOUT guards pass")
        return res.finish()
    return res.finish()


def _merge(res: Result, other: Result, prefix: str) -> Result:
    res.inputs["inner"] = other.validator
    for f in other.findings:
        if f.severity == BLOCK and not f.approved_by:
            res.add(f.rule_id, BLOCK, f"{prefix}: {f.message}", path=f.path, evidence=f.evidence,
                    remediation=f.remediation)
    return res.finish()


def _rel_repo_path(path: str, cwd: str | None = None) -> str:
    p = Path(path)
    if not p.is_absolute() and cwd:
        p = Path(cwd) / p
    try:
        p = p.resolve()
    except OSError:
        p = Path(path)
    text = str(p).replace("\\", "/")
    lower = text.lower()
    module_tasks = str(tasks_root(cwd)).replace("\\", "/").lower() + "/"
    for prefix in ALWAYS_ALLOW_WRITE_PREFIXES + (module_tasks,):
        if lower.startswith(prefix) or lower.startswith(prefix.rstrip("/")):
            return ""  # empty => always allowed (task workspace)
    # Prefer a path relative to cwd so approved_paths globs match; a file outside cwd (the session sits in a
    # subfolder, e.g. ui-test/, and writes .adlc/...) is relative to its own git top, never its bare name.
    root = Path(cwd).resolve() if cwd else p.parent
    try:
        return p.resolve().relative_to(root).as_posix()
    except ValueError:
        pass
    start = p.parent
    while not start.is_dir() and start != start.parent:
        start = start.parent
    top = _git_top(start)
    if top:
        try:
            return p.resolve().relative_to(top).as_posix()
        except ValueError:
            pass
    return p.name


def _outside_repos(path: str, cwd: str | None) -> bool:
    """An absolute path in no git checkout (agent memory, a scratchpad under an 8.3 temp name, a download folder) is not
    a repository change, so scope.approved_paths does not apply. Paths in a checkout, or relative ones, stay guarded."""
    p = Path(path)
    if not p.is_absolute():
        return False
    if cwd:
        try:
            if p.resolve().is_relative_to(Path(cwd).resolve()) or p.is_relative_to(Path(cwd)):
                return False                          # the session's own folder stays guarded, git or not
        except OSError:
            return False
    start = p.parent
    while not start.is_dir() and start != start.parent:
        start = start.parent
    return _git_top(start) is None


def _git_top(start: Path) -> Path | None:
    try:
        r = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                           encoding="utf-8", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() else None


TEST_DESIGN_STATES = {"TESTCASE_DESIGN", "TESTCASE_REVIEW"}


def pre_code(doc: dict, rel: str, template: dict | None = None) -> str:
    """B229: '' or why a change to `rel` (repository-relative) comes before its time. CONFIG-FILES-SPLIT edited 13
    classes at INTAKE and REVIEW-ROUND-3 removed headers in 573 files at INPUT_VALIDATION; nothing refused them, so the
    analysis, design and plan the person approves came after the code. Before IMPLEMENTATION on the task's path only
    the task folder and `.adlc/` change; in test design states, tests too. A caller with many paths passes `template`."""
    if template is None:
        from .manifest import load_template
        template = load_template(doc.get("task_type")) or {}
    path = template.get("path") or []
    state = doc.get("current_state") or ""
    if "IMPLEMENTATION" not in path or state not in path or path.index(state) >= path.index("IMPLEMENTATION"):
        return ""
    rel = rel.replace("\\", "/")
    if rel.startswith((".adlc-work/", ".adlc/")) or rel in (".adlc-work", ".adlc"):
        return ""
    if state in TEST_DESIGN_STATES and test_path(rel):
        return ""
    return (f"the task is at {state}: source changes start at IMPLEMENTATION, after the plan the person approves "
            "(`adlc manifest <m> --next` lists what is left; changes already made stay: catch the task up, "
            "orchestrator.md 'work was done ahead of its state')")


TEST_FREEZE_TYPES = {"refactor", "service-consolidation", "review-round"}


def _message_file_text(command: str, cwd: str | None = None) -> str:
    """B233: the text of a `git commit -F <file>` / `--file=<file>` message. REVIEW-ROUND-3 wrote its message, with a
    Co-Authored-By trailer, to a scratch file and committed with -F, so GRD-010, which read only the command, let it
    through."""
    import shlex
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        words = command.split()
    out = []
    for i, w in enumerate(words):
        path = ""
        if w in ("-F", "--file") and i + 1 < len(words):
            path = words[i + 1]
        elif w.startswith("--file="):
            path = w.split("=", 1)[1]
        elif w.startswith("-F") and len(w) > 2 and not w.startswith("--"):
            path = w[2:]
        if path and path != "-":
            f = Path(path) if Path(path).is_absolute() or not cwd else Path(cwd) / path
            try:
                out.append(f.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
    return "\n".join(out)


def _test_comment_only(repo: str, old: str, new: str) -> bool:
    try:
        before = subprocess.run(["git", "-C", repo, "show", f"HEAD:{old}"], capture_output=True, timeout=15)
        if before.returncode != 0:
            return False
        after = (Path(repo) / new).read_text(encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return False
    from .test_integrity import _comment_only
    return _comment_only(before.stdout.decode("utf-8", "replace"), after, new)


def unapproved_test_edit(doc: dict, rel: str, repo: str = "", source: str = "") -> str:
    """B222: an existing test in a behaviour-preserving or review-round task changes only under a test_change naming
    it. The Write/Edit target and, after a shell call, every modified tracked test file are checked, so a script that
    rewrites a test (python - <<EOF ... open(p,'w')) is stopped at once, not at the gate."""
    if (doc.get("task_type") or "") not in TEST_FREEZE_TYPES or not test_path(rel):
        return ""
    rel = rel.replace("\\", "/")
    names = [n for n in (rel, (source or "").replace("\\", "/")) if n]     # a renamed test counts under its old name
    for rec in doc.get("approvals") or []:
        if rec.get("action") != "test_change" or not rec.get("approver") or rec.get("removed_at"):
            continue
        scope = str(rec.get("scope") or "").replace("\\", "/")
        for n in names:
            if scope == n or scope.endswith("/" + n) or n.endswith("/" + scope) or scope == n.rsplit("/", 1)[-1]:
                return ""
    if repo and _test_comment_only(repo, source or rel, rel):
        return ""                                  # wording in comments only (the gate treats it the same way)
    tid = doc.get("task_id") or "<task>"
    return (f"{rel} is an existing test and no test_change names it: the person approves the change first "
            f"(adlc approval add --id {tid} --for test_change --target {rel} --approver \"<person>\" --reason \"<why>\")")


def test_path(rel: str) -> bool:
    """A file the adversarial twin is allowed to add. Product source is everything else."""
    text = rel.replace("\\", "/")
    if re.search(r"(^|/)(src/test|src/tests|tests|test|__tests__)(/|$)", text, re.I):
        return True
    name = text.rsplit("/", 1)[-1]
    return bool(re.search(r"(Test|Tests|Spec)\.[A-Za-z0-9]+$|_test\.[A-Za-z0-9]+$|\.spec\.[A-Za-z0-9]+$", name))


def check_write(path: str, manifest_path: str | None = None, cwd: str | None = None) -> Result:
    return _name_task(_check_write(path, manifest_path, cwd), manifest_path)


def adlc_roots() -> list[Path]:
    """GRD-020: the ADLC Framework checkout this guard runs from, and the plugin root Claude Code names."""
    roots = [Path(__file__).resolve().parents[2]]
    env = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env:
        try:
            roots.append(Path(env).resolve())
        except OSError:
            pass
    return roots


def _in_adlc(path: str, cwd: str | None) -> bool:
    """A write into ADLC Framework from a task session that does not itself work in the ADLC Framework checkout. A blocked session
    must not change the rules that block it: an ADLC Framework fix goes to its own PR and reaches a task through
    `adlc version --ack` (core/operating-prompt.md, ADLC Framework blockers)."""
    try:
        p = Path(path) if Path(path).is_absolute() else Path(cwd or ".") / path
        p = p.resolve()
        here = Path(cwd).resolve() if cwd else None
    except OSError:
        return False
    for root in adlc_roots():
        if p.is_relative_to(root) and not (here and here.is_relative_to(root)):
            return True
    return False


_WRITE_INTO = r"""(?:>>?|\btee\s+(?:-a\s+)?|\bOut-File\s+(?:-FilePath\s+)?|\bSet-Content\s+(?:-Path\s+)?|\bAdd-Content\s+(?:-Path\s+)?)\s*['"]?"""


def _shell_writes_adlc(command: str) -> str:
    """GRD-020 for a shell call: a redirect, tee or *-Content into ADLC Framework, or sed -i / cp / mv naming an ADLC Framework path."""
    text = command.replace("\\", "/")
    for root in adlc_roots():
        forms = {root.as_posix()}
        r = root.as_posix()
        if len(r) > 2 and r[1] == ":":
            forms.add(f"/{r[0].lower()}{r[2:]}")              # Git Bash: D:/x -> /d/x
        scripts = _script_texts(command)
        for form in forms:
            esc = re.escape(form)
            if re.search(_WRITE_INTO + esc, text, re.I):
                return form
            for part in re.split(r"\|\||&&|[;|\n]", text):
                if re.search(esc, part, re.I) and (re.search(r"\bsed\b.*\s-[a-zA-Z]*i\b", part)
                                                   or re.search(r"(^|\s)(cp|mv|Copy-Item|Move-Item)\s", part)):
                    return form
            # B183: the same session changed ADLC through `python fix.py` / `python - <<EOF` and made a branch there.
            named = re.sub(r"(" + esc + r"/bin/adlc(\.cmd)?\b|\b(cd|pushd|Set-Location)\s+['\"]?" + esc
                           + r"(/validators)?/?(?=['\"]?(\s|$)))", " ", text, flags=re.I)   # running adlc is not a write
            # B239: ADLC's bin folder in a PATH list (`export PATH="<root>/bin:$PATH"`) runs adlc too; SPLIT-HOTLIST was
            # refused for that plus a python heredoc that rewrote its own DESIGN.md
            named = re.sub(esc + r"/bin/?(?=[:;'\"]|\s|$)", " ", named, flags=re.I)
            if re.search(esc, named, re.I) and INTERPRETER.search(text) and CODE_WRITE.search(named):
                return form
            inside = False
            for part in re.split(r"\|\||&&|[;|\n]", text):
                if re.search(r"(^|\s)(cd|pushd|Set-Location)\s+['\"]?" + esc, part, re.I):
                    inside = True
                elif re.search(r"(^|\s)(cd|pushd|Set-Location)\s", part, re.I):
                    inside = False
                if GIT_CHANGE.search(part) and (inside or re.search(r"\bgit\s+-C\s+['\"]?" + esc, part, re.I)):
                    return form
            for body in scripts:
                if re.search(esc, body, re.I) and (CODE_WRITE.search(body) or GIT_CHANGE.search(body)):
                    return form
    return ""


# B183: what changes files or the repository when it runs: a write call in a script, or a git command that moves HEAD,
# makes a branch, or writes a commit or patch. Read-only git (status, log, diff, show) is not here.
CODE_WRITE = re.compile(r"(open\s*\([^)]*['\"][rb]*[wax+]|\.write_text\s*\(|\.write_bytes\s*\(|\.write\s*\(|shutil\.(copy|move)"
                        r"|os\.(replace|rename|remove)|Set-Content|Out-File|writeFileSync|fs\.write)", re.I)
GIT_CHANGE = re.compile(r"\bgit\b[^;&|\n]*?\s(checkout\s+-[bB]|switch\s+-[cC]|branch\s+(?!-)[\w./-]+|commit|apply|am|"
                        r"cherry-pick|merge|rebase|reset|restore|revert|worktree\s+add|checkout\s+(?!--?\s)\S+)\b")
INTERPRETER = re.compile(r"(^|[\s;&|(])(python3?|py|node|pwsh|powershell|ruby|perl)(\.exe)?\s", re.I)


def _script_texts(command: str) -> list[str]:
    """The text of each script file the command runs (`python fix.py`, `bash x.sh`), normalised to forward slashes."""
    out = []
    for word in re.findall(r"""['"]?([^\s'";|&]+\.(?:py|ps1|sh|js|rb|pl))['"]?""", command):
        try:
            out.append(Path(word).read_text(encoding="utf-8", errors="replace").replace("\\", "/"))
        except OSError:
            continue
    return out


SOURCE_PATH = r"(?i)(src/|[/\\]test[/\\]|test/)"


def _sed_edits_source(command: str) -> bool:
    """GRD-016: sed that changes a source or test file in place, or writes into one through a redirect.

    A read (`sed -n 10,20p src/...`) or a sed that only reformats piped output is not an edit (B73).
    """
    for part in re.split(r"\|\||&&|[;|\n]", command):
        if not re.search(r"\bsed\b", part):
            continue
        in_place = re.search(r"\bsed\b(?:\s+-[^\s]+)*?\s+-[a-zA-Z]*i\b", part) or "--in-place" in part
        if in_place and re.search(SOURCE_PATH, part):
            return True
        if re.search(r">\s*\S*" + SOURCE_PATH.replace("(?i)", ""), part, re.I):
            return True
    return False


def _specialist_packet(path: str) -> bool:
    text = path.replace("\\", "/")
    if "/packets/refs/" in text or "/packets/decisions/" in text:
        return False
    name = text.rsplit("/", 1)[-1]
    if name in {"HANDOFF.md", "REPO.md"}:
        return False
    return "/packets/" in text and name.endswith(".md") and name[:-3].replace("-", "_").isupper()


def _change_kind(code: str) -> str:
    """B144: the kind of change, not which porcelain column holds it. `git add` turns ` M` into `M ` and `??` into
    `A `; keyed on the raw code, staging commit B re-reported (GRD-012) two files already reported and reviewed."""
    c = code.replace(" ", "")
    if "D" in c:
        return "D"
    if "R" in c or "C" in c:
        return "R"
    if "?" in c or "A" in c:
        return "A"
    return "M"


def _seen_key(key: str) -> str:
    """A `.guard-post-seen` row in either form (raw porcelain code before B144, change kind after)."""
    parts = key.split("|", 2)
    return f"{parts[0]}|{_change_kind(parts[1])}|{parts[2]}" if len(parts) == 3 else key


def _porcelain(repo: str) -> list[tuple[str, str]]:
    """(status code, path) for each changed path, including a rename's source. NUL-separated so names with spaces stay whole."""
    try:
        out = subprocess.run(["git", "-C", repo, "status", "--porcelain", "-z"], capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    parts = out.stdout.decode("utf-8", "replace").split("\0")
    rows: list[tuple[str, str]] = []
    index = 0
    while index < len(parts):
        item = parts[index]
        index += 1
        if len(item) < 4:
            continue
        code, dest = item[:2], item[3:]
        source = ""
        if "R" in code or "C" in code:
            source = parts[index] if index < len(parts) else ""
            index += 1
        for path in (source, dest):
            path = path.strip().strip('"').replace("\\", "/")
            if path:
                rows.append((code, path))
    return rows


def post_shell(manifest_path: str, cwd: str | None = None) -> Result:
    """After a shell call, new git changes must still sit inside scope, and the manifest checksum must hold."""
    from .change_scope import SENSITIVE, _match
    from .manifest import manifest_tampered
    res = Result("guard-post", inputs={"manifest": manifest_path})
    bad = manifest_tampered(manifest_path)
    if bad:
        res.add("GRD-013", BLOCK, bad)
    try:
        doc = _load(manifest_path)
    except (OSError, json.JSONDecodeError) as e:
        res.add("GRD-001", BLOCK, f"cannot read task manifest: {e}")
        return res.finish()
    approved = (doc.get("scope") or {}).get("approved_paths") or []
    from .change_scope import scope_grants
    grants = scope_grants(doc)                     # scope_change items and the approved plan's named areas (I127)

    def granted(path: str) -> bool:
        return any(_match(path, g) for _, g in grants)

    seen_file = Path(manifest_path).with_name(".guard-post-seen")
    try:
        seen = {_seen_key(k) for k in seen_file.read_text(encoding="utf-8").splitlines()}
    except OSError:
        seen = set()
    now: set[str] = set()
    from .brief import frozen_globs, frozen_reason
    from .manifest import load_template
    template = load_template(doc.get("task_type")) or {}
    for entry in (doc.get("scope") or {}).get("repositories") or []:
        repo = entry.get("path") or ""
        if not repo or not Path(repo).is_dir():
            continue
        rows = _porcelain(repo)
        # Read once, not per path: with 2,478 changed files the hook ran past its 30 s limit and reported nothing.
        globs = frozen_globs(repo) if rows else []
        renamed, sources = {}, set()                   # B222: a rename is judged on its new path, with its old name
        for i in range(len(rows) - 1):
            if "R" in rows[i][0] and rows[i][0] == rows[i + 1][0] and rows[i][1] not in renamed:
                renamed[rows[i + 1][1]] = rows[i][1]
                sources.add(rows[i][1])
        early_paths = [p for _, p in rows if p not in sources and pre_code(doc, p, template)]
        codes = dict((p, c) for c, p in rows)
        keys = {p: f"GRD-024|{_change_kind(codes[p])}|{p}" for p in early_paths}
        now.update(keys.values())
        fresh = [p for p in early_paths if keys[p] not in seen]     # each early change is reported once
        if fresh:
            res.add("GRD-024", BLOCK, f"{len(fresh)} file(s) changed in {Path(repo).name} before "
                        f"IMPLEMENTATION: {', '.join(fresh[:8])}" + (" ..." if len(fresh) > 8 else "")
                        + "; " + pre_code(doc, fresh[0], template).split(": ", 1)[-1], path=fresh[0],
                        remediation="stop editing; finish the analysis, design and plan, and show the person the "
                                    "changes already made before they are kept")
        for code, path in rows:
            why = frozen_reason(doc, repo, path, globs)
            if why:
                rule, msg = "GRD-022", why
                key = f"{rule}|{_change_kind(code)}|{path}"
                now.add(key)
                if key not in seen:
                    res.add(rule, BLOCK, msg, path=path,
                            remediation="leave the base file; a new file on this branch is free. "
                                        "A person records an exception on gate frozen_file whose scope names the path")
                continue
            kind_code = code.strip()
            if ("M" in kind_code or "R" in kind_code) and path not in sources:
                why = unapproved_test_edit(doc, path, repo, renamed.get(path, ""))
                if why:
                    key = f"GRD-023|{_change_kind(code)}|{path}"
                    now.add(key)
                    if key not in seen:
                        res.add("GRD-023", BLOCK, why, path=path,
                                remediation="restore it (git checkout -- <file>) until the person approves the test_change")
                    continue
            if granted(path):                      # a recorded scope_change names it (B80)
                continue
            if os.environ.get("ADLC_ROLE") == "adversarial-twin":
                kind = code
                if not test_path(path):
                    rule, msg = "GRD-021", f"shell change {path} is product code; the adversarial twin may only add a failing test"
                elif "D" in kind or kind.strip() in {"M", "MM"}:
                    rule, msg = "GRD-021", f"shell change {path} edits an existing test; the twin may only add a new one"
                else:
                    rule = ""
                if rule:
                    key = f"{rule}|{_change_kind(code)}|{path}"
                    now.add(key)
                    if key not in seen:
                        res.add(rule, BLOCK, msg, path=path,
                                remediation="add a new test under the approved test tree; leave product source and existing tests unchanged")
                    continue
            if any(_match(path, s) for s in SENSITIVE):
                rule, msg = "GRD-012", f"shell change touches sensitive path {path}"
            elif approved and not any(_match(path, p) for p in approved):
                rule, msg = "GRD-011", f"shell change {path} is outside scope.approved_paths"
            else:
                continue
            key = f"{rule}|{_change_kind(code)}|{path}"
            now.add(key)
            if key not in seen:                    # each change is reported once, not after every command (B80)
                res.add(rule, BLOCK, msg, path=path)
    try:
        seen_file.write_text("\n".join(sorted(now)), encoding="utf-8")
    except OSError:
        pass
    return res.finish()


EVIDENCE_JSON = re.compile(r"(?i)\.adlc-work[/\\]tasks[/\\][^/\\]+[/\\]evidence[/\\][^/\\]+\.json$")
EVIDENCE_REDIRECT = re.compile(r"(?i)(?P<op>>>?|\btee(?:\s+-a)?|out-file|set-content|add-content)\s*['\"]?"
                               r"(?P<path>[^\s'\";|&]*evidence[/\\][^\s'\";|&/\\]+\.json)(?=$|[\s'\";|&)])")
ADLC_CALL = re.compile(r"(^|[\s(])(python(\.exe)?\s+-m\s+)?adlc(\.py|_cli\.py)?\s")


def _hand_written_evidence(command: str) -> str:
    """B130: a builder wrote evidence/repair2b-*.json with a shell redirect instead of `adlc run`. A redirect is
    fine only when what writes the file is adlc itself (`adlc gates refresh --json > evidence/gates.json`)."""
    for part in re.split(r"\|\||&&|[;\n]", command):
        for m in EVIDENCE_REDIRECT.finditer(part):
            if not ADLC_CALL.search(part[:m.start()]):
                return m.group("path")
    return ""


def _check_write(path: str, manifest_path: str | None = None, cwd: str | None = None) -> Result:
    res = Result("guard", inputs={"path": path, "manifest": manifest_path or ""})
    if EVIDENCE_JSON.search(str(path).replace("\\", "/")):
        res.add("GRD-019", BLOCK, f"{path} is a task evidence record: records come from `adlc run`, not by hand",
                path=path, remediation="adlc run --repo <repo> --out <task>/evidence/<name>.json -- <command>")
        return res.finish()
    if _specialist_packet(path) and os.environ.get("ADLC_SUBAGENT") != "1":
        res.add("GRD-015", BLOCK, f"{path} is a specialist packet: the subagent submits it, the orchestrator does not write it",
                path=path, remediation="the specialist writes the packet, then runs adlc packet submit")
        return res.finish()
    if manifest_path and _in_adlc(path, cwd):
        res.add("GRD-020", BLOCK, f"{path} is ADLC Framework itself: a task session does not change the rules it is gated by",
                path=path, remediation="a false block: the person records `adlc approval add --exception --gate <gate>`; "
                "the ADLC Framework fix goes to its own PR (core/operating-prompt.md, ADLC Framework blockers)")
        return res.finish()
    rel = _rel_repo_path(path, cwd)
    if rel == "" or _scratch(path, cwd) or _outside_repos(path, cwd):
        return res.finish()
    if os.environ.get("ADLC_ROLE") == "adversarial-twin":
        target = Path(rel) if Path(rel).is_absolute() else (Path(cwd) / rel if cwd else Path(rel))
        if not test_path(rel):
            res.add("GRD-021", BLOCK, f"{rel} is product code; the adversarial twin may only add a failing test",
                    path=rel, remediation="add a new test under the approved test tree")
            return res.finish()
        if target.exists():
            res.add("GRD-021", BLOCK, f"{rel} already exists; the twin may only add a new test",
                    path=rel, remediation="leave the existing test unchanged")
            return res.finish()
    if not manifest_path:
        return res.finish()  # drafting without a task is allowed; shipping is not
    try:
        doc = _load(manifest_path)
    except (OSError, json.JSONDecodeError) as e:
        res.add("GRD-001", BLOCK, f"cannot read task manifest: {e}")
        return res.finish()
    from .brief import frozen_reason
    target = Path(path)
    if not target.is_absolute():
        target = (Path(cwd) / target) if cwd else Path.cwd() / target
    try:
        target = target.resolve()
    except OSError:
        pass
    repo = _git_top(target if target.is_dir() else target.parent)
    frozen_repo, frozen_rel = cwd or "", rel
    if repo is not None:
        try:
            frozen_rel = target.relative_to(repo).as_posix()
            frozen_repo = str(repo)
        except ValueError:
            pass
    why = frozen_reason(doc, frozen_repo, frozen_rel) if frozen_rel else ""
    if why:
        res.add("GRD-022", BLOCK, why, path=rel,
                remediation="leave the base file; a new file on this branch is free. "
                            "A person records an exception on gate frozen_file whose scope names the path")
        return res.finish()
    early = pre_code(doc, frozen_rel) if frozen_rel and repo is not None else ""
    if early:
        res.add("GRD-024", BLOCK, f"{rel}: {early}", path=rel)
        return res.finish()
    if frozen_rel and target.is_file():
        why = unapproved_test_edit(doc, frozen_rel)          # B222: an existing test, no test_change (an Edit is
        # judged before it lands, so a comment-only Edit is not told apart here; the person approves or the shell path)
        if why:
            res.add("GRD-023", BLOCK, why, path=rel)
            return res.finish()
    approved = doc.get("scope", {}).get("approved_paths") or []
    from .change_scope import scope_grants
    grants = scope_grants(doc)                     # scope_change items and the approved plan's named areas (I127)

    def granted(item: str) -> str | None:
        for who, g in grants:
            if _match(item, g):
                return who
        return None

    if not approved:
        if any(_match(rel, s) for s in ("src/**", "**/src/**", "api-test/**", "helm/**",
                                         "db_upgrade_scripts/**", ".github/**")):
            res.add("GRD-004", BLOCK, f"{rel} has no scope.approved_paths yet (plan first)",
                    path=rel, remediation="IMPLEMENTATION_PLAN must list approved_paths before module edits")
        return res.finish()
    if not any(_match(rel, p) for p in approved):
        f = res.add("GRD-004", BLOCK, f"{rel} is outside scope.approved_paths", path=rel,
                    remediation="impact analysis + approval scope_change naming the file")
        f.approved_by = granted(rel)
    if any(_match(rel, s) for s in SENSITIVE) and not granted(rel):
        f = res.add("GRD-004", BLOCK, f"{rel} is a CI/build/deploy/config file (needs scope_change)", path=rel)
        f.approved_by = granted(rel)
    return res.finish()


def check_read(path: str, cwd: str | None = None, manifest_path: str | None = None) -> Result:
    return _name_task(_check_read(path, cwd), manifest_path)


def _check_read(path: str, cwd: str | None = None) -> Result:
    """Refuse dump files and oversized Reads so the model cannot load a report or a 4k-line class."""
    res = Result("guard", inputs={"path": path, "action": "read"})
    if not path:
        return res.finish()
    p = Path(path)
    if not p.is_absolute() and cwd:
        p = Path(cwd) / p
    text = str(p).replace("\\", "/")
    if DUMP_NAME.search(text):
        res.add("GRD-007", BLOCK, f"do not Read {p.name}: use `adlc clip --file` or a validator", path=text)
        return res.finish()
    try:
        size = p.stat().st_size
    except OSError:
        return res.finish()
    if size > READ_MAX_BYTES:
        res.add("GRD-008", BLOCK, f"{p.name} is {size} bytes (max {READ_MAX_BYTES}): Grep/clip, do not Read the whole file",
                path=text, remediation="python -m adlc clip --file <path>")
    return res.finish()


def run(kind: str, target: str, manifest_path: str | None = None, cwd: str | None = None) -> Result:
    if kind == "shell":
        return check_shell(target, manifest_path)
    if kind == "write":
        return check_write(target, manifest_path, cwd)
    if kind == "read":
        return check_read(target, cwd)
    return Result.not_run("guard", f"unknown kind {kind!r}")
