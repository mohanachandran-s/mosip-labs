"""adlc observe: a watcher session reads an ADLC Framework work session's transcript and finds ADLC Framework bugs and gaps.

The watcher is a separate Claude Code session, started in the ADLC Framework checkout (not a subagent of the work session):
its tokens stay out of the task's budget, the orchestrator never acts on its findings mid-task, and GRD-020 keeps the
work session from changing ADLC Framework. See skills/observe/SKILL.md for the loop.

  python -m adlc observe <session id | transcript.jsonl>            digest of the turns since the last mark
  python -m adlc observe <session> --since <line> [--no-mark]       from a given line; leave the mark alone
  python -m adlc observe <session> --wait [--quiet 90] [--poll 15]  block until new turns have gone quiet
  python -m adlc observe <session> --follow                         one line per quiet spell (a Monitor command)
  python -m adlc observe <session> --start                          the command that opens the watcher session

  OBS-001  no transcript for that session id (searched ~/.claude/projects/*/<id>*.jsonl)
  OBS-002  the turns read, the new mark and the signals found                         INFO

Signals are what a watcher looks at first: an ADLC Framework BLOCK by rule id, a guard denial, a crash (Traceback,
SyntaxError, NOT_RUN), a background run or subagent that was killed or failed, a usage limit, a denied permission,
the agent opening ADLC Framework's own source (`source <file>.py`), and a turn that ends on a question to the person,
which is printed whole. A signal is a place to read, not a finding: the watcher sorts it with core/operating-prompt.md L.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from .result import BLOCK, INFO, Result

PROJECTS = Path.home() / ".claude" / "projects"
STATE_DIR = Path.home() / ".adlc" / "observe"
SIGNALS = (
    ("block", re.compile(r"\bBLOCK\s+([A-Z]{2,5}-\d{3})")),
    ("guard", re.compile(r"ADLC Framework guard:?\s*(GRD-\d{3})")),
    ("crash", re.compile(r"(Traceback \(most recent call last\)|SyntaxError|\[NOT_RUN\][^\n]{0,80})")),
    ("killed", re.compile(r"(was stopped because[^\n]{0,60}|status>killed<|status>failed<)")),
    ("limit", re.compile(r"(hit your [\w-]+ limit[^\n]{0,40})")),
    ("denied", re.compile(r"(Permission to use \S+ (?:has been )?denied|doesn't want to proceed)")),
)


def find(session: str) -> Path | None:
    p = Path(session)
    if p.suffix == ".jsonl" and p.is_file():
        return p
    if not PROJECTS.is_dir() or not re.fullmatch(r"[0-9a-fA-F-]{6,}", session):
        return None
    hits = sorted(PROJECTS.glob(f"*/{session}*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
    return hits[0] if hits else None


def _state(transcript: Path, state: str | None) -> Path:
    return Path(state) if state else STATE_DIR / f"{transcript.stem}.json"


def read_mark(transcript: Path, state: str | None = None) -> int:
    try:
        return int(json.loads(_state(transcript, state).read_text(encoding="utf-8")).get("line", 0))
    except (OSError, ValueError, AttributeError):
        return 0


def write_mark(transcript: Path, line: int, state: str | None = None) -> None:
    sp = _state(transcript, state)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"transcript": str(transcript), "line": line,
                              "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}), encoding="utf-8")


def _lines(transcript: Path) -> list[str]:
    return transcript.read_text(encoding="utf-8", errors="replace").splitlines()


def _conversation(raw: str) -> dict | None:
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("type") in ("user", "assistant") else None


def _result_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c
    return " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))


def _cut(text: str, width: int) -> str:
    text = text.strip()
    return text if len(text) <= width else text[:width] + f" ...[{len(text) - width} more chars]"


# I88: the agent opening ADLC Framework's own source means a message or --next did not tell it what to run (operating prompt L)
SOURCE = re.compile(r"validators[/\\]+adlc[/\\]+(\w+\.py)")


def _signals(text: str, n: int, tally: dict[str, list[int]]) -> None:
    for name, rx in SIGNALS:
        for m in rx.finditer(text):
            at = tally.setdefault(f"{name} {m.group(1)[:60]}", [])
            if n not in at:
                at.append(n)


def digest(session: str, since: int | None = None, mark: bool = True, state: str | None = None,
           width: int = 1500) -> tuple[str, Result]:
    res = Result("observe", inputs={"session": session})
    tp = find(session)
    if not tp:
        res.add("OBS-001", BLOCK, f"no transcript for {session} under {PROJECTS}",
                remediation="pass the session id from the work session, or the .jsonl path")
        return "", res.finish()
    lines = _lines(tp)
    start = read_mark(tp, state) if since is None else max(since, 0)
    out, tally, asks = [], {}, []
    last_assistant = ""
    for n, raw in enumerate(lines[start:], start + 1):
        d = _conversation(raw)
        if not d:
            continue
        who, ts = d["type"], str(d.get("timestamp", ""))[11:19]
        content = (d.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
        for b in blocks:
            if not isinstance(b, dict):
                continue
            kind = b.get("type")
            if kind == "text":
                text = b.get("text", "")
                # I88: a question to the person is what the watcher reports; never cut it
                whole = who == "assistant" and text.rstrip().endswith("?")
                out.append(f"{n} {ts} {who}: {text.strip() if whole else _cut(text, width)}")
                if who == "assistant":
                    last_assistant = text
                else:
                    _signals(text, n, tally)            # task notifications and hook messages arrive as user text
            elif kind == "tool_use":
                call = json.dumps(b.get("input"), ensure_ascii=False)
                out.append(f"{n} {ts} tool: {_cut(call, width // 3)}")
                for m in SOURCE.finditer(call):
                    at = tally.setdefault(f"source {m.group(1)}", [])
                    if n not in at:
                        at.append(n)
            elif kind == "tool_result":
                text = _result_text(b)
                out.append(f"{n} {ts} result: {_cut(text, width // 2)}")
                _signals(text, n, tally)
        if who == "assistant" and last_assistant.rstrip().endswith("?"):
            asks.append(n)
            last_assistant = ""
    head = [f"{tp.name}: lines {start + 1}..{len(lines)}"]
    if tally:
        head.append("signals: " + "; ".join(f"{k} at {','.join(map(str, v[:5]))}" for k, v in sorted(tally.items())))
    if asks:
        head.append(f"asks the person at lines {','.join(map(str, asks[-3:]))}")
    if mark:
        write_mark(tp, len(lines), state)
    res.inputs.update(transcript=str(tp), start=start, end=len(lines), signals=sorted(tally))
    res.add("OBS-002", INFO, f"read lines {start + 1}..{len(lines)}; {len(tally)} signal(s); "
            f"{len(asks)} question(s) to the person"
            + ("; mark moved" if mark else "; mark kept"))
    return "\n".join(head + [""] + out), res.finish()


def _is_turn(raw: str) -> bool:
    return '"type":"user"' in raw or '"type":"assistant"' in raw or '"type": "user"' in raw or '"type": "assistant"' in raw


def _count(tp: Path, after: int = 0) -> tuple[int, int, int]:
    """(turns, lines, turns after line `after`). B166: only a turn wakes the watcher, not a data-flow or queue line."""
    lines = _lines(tp)
    turns = [n for n, raw in enumerate(lines, 1) if _is_turn(raw)]
    return len(turns), len(lines), sum(1 for n in turns if n > after)


def wait(session: str, quiet_s: float = 90, poll_s: float = 15, follow: bool = False,
         state: str | None = None, timeout_s: float | None = None) -> int:
    """Block until turns newer than the mark have stopped coming for `quiet_s`; print one line. --follow keeps going."""
    tp = find(session)
    if not tp:
        print(f"OBS-001 no transcript for {session}", flush=True)
        return 2
    start = time.monotonic()
    seen_at = read_mark(tp, state)
    count, total, _ = _count(tp)
    last_change = time.monotonic()
    while True:
        time.sleep(poll_s)
        now_count, now_total, new_turns = _count(tp, seen_at)
        if now_count != count:
            count, total, last_change = now_count, now_total, time.monotonic()
        elif new_turns and time.monotonic() - last_change >= quiet_s:
            print(f"{tp.stem[:8]} quiet at line {now_total} ({new_turns} new turn(s) since line "
                  f"{seen_at}): run `adlc observe {tp.stem}`", flush=True)
            if not follow:
                return 0
            seen_at = now_total
        if timeout_s and time.monotonic() - start > timeout_s:
            return 0


def start_command(session: str, root: Path | None = None) -> str:
    root = root or Path(__file__).resolve().parents[2]
    return (f'cd "{root}"\n'
            f'claude --plugin-dir "{root}" "/adlc:observe {session}"\n'
            "Open it in its own terminal or app session, in the ADLC Framework checkout, not in the work session.")


def main_observe(a) -> int:
    if a.obs_start:
        sys.stdout.buffer.write((start_command(a.obs_session) + "\n").encode("utf-8"))
        return 0
    if a.obs_wait or a.obs_follow:
        return wait(a.obs_session, a.obs_quiet, a.obs_poll, a.obs_follow, a.obs_state)
    text, res = digest(a.obs_session, a.obs_since, not a.obs_no_mark, a.obs_state, a.obs_width)
    out = res.to_json() if a.json else (text + "\n\n" + res.to_text() if text else res.to_text())
    sys.stdout.buffer.write((out + "\n").encode("utf-8"))
    return {"PASS": 0, "FAIL": 1}.get(res.status, 2)
