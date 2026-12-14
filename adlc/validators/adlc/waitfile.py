"""`adlc wait`: block until a log shows a line, or stops growing, without starting a child process (I112).

  WAT-001  the log matched --until, or stayed unchanged for --quiet seconds                INFO
  WAT-002  --timeout passed first                                                          BLOCK
  WAT-003  nothing to wait for (no --until and no --quiet), or a bad --until regex           BLOCK

Agents blocked from a foreground `sleep` waited for background Maven runs with `read -t 5 < <(tail -f /dev/null)`.
On Git Bash every iteration left a `tail -f /dev/null` running: 443 tail.exe holding ~2.5 GB on PMS-INTO-ADMIN, and the
laptop crawled. This polls the file from Python and returns; GRD-023 refuses the `tail -f /dev/null` form.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from .result import BLOCK, INFO, Result


def _tail(path: Path, size: int = 4000) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - size))
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def wait(file: str, until: str | None = None, timeout: float = 600, quiet: float | None = None,
         poll: float = 2.0, clock=time.monotonic, sleep=time.sleep) -> Result:
    res = Result("wait", inputs={"file": file, "until": until or "", "timeout": timeout, "quiet": quiet or 0})
    if not until and not quiet:
        res.add("WAT-003", BLOCK, "pass --until <regex> and/or --quiet <seconds>")
        return res.finish()
    try:
        pattern = re.compile(until) if until else None
    except re.error as e:
        res.add("WAT-003", BLOCK, f"--until is not a regex: {e}")
        return res.finish()
    path = Path(file)
    start = clock()
    last, still_since, offset = None, start, 0
    while True:
        now = clock()
        try:
            st = path.stat()
            sig = (st.st_size, st.st_mtime)
        except OSError:
            sig = None
        if pattern and sig:
            with path.open("rb") as fh:                       # read only what is new since the last poll
                if sig[0] < offset:
                    offset = 0                                # truncated or replaced: read from the top again
                fh.seek(max(0, offset - 2000))                # overlap, so a line split across polls still matches
                chunk = fh.read().decode("utf-8", errors="replace")
                offset = sig[0]
            m = pattern.search(chunk)
            if m:
                res.add("WAT-001", INFO, f"{path.name}: matched {m.group(0)[:200]!r} after {now - start:.0f}s")
                return res.finish()
        if sig != last:
            last, still_since = sig, now
        elif quiet and sig and now - still_since >= quiet:
            res.add("WAT-001", INFO, f"{path.name}: unchanged for {quiet:.0f}s after {now - start:.0f}s; last lines:\n"
                    + "\n".join(_tail(path).splitlines()[-5:]))
            return res.finish()
        if now - start >= timeout:
            res.add("WAT-002", BLOCK, f"{path.name}: {'no match' if pattern else 'still changing'} after {timeout:.0f}s"
                    + ("" if sig else " (the file does not exist)"),
                    remediation="check the run is alive (adlc service list / the background task); wait again or stop it")
            return res.finish()
        sleep(min(poll, max(0.05, timeout - (now - start))))
