"""Proportionate design: the simplest way first, the precedent cited, and every cost of "keep it the same" a decision
(I166, the architect review of a three-service merge that ADLC over-built).

Called from `manifest --to` when a task started on 1.7.0 or later leaves IMPACT_ANALYSIS or DESIGN.

packets/IMPACT_ANALYSIS.md
  ## Prior art            how the same change was done before in this programme (an earlier merge, an upstream
                          branch, a config repository), with refs; or "none found:" and where you looked
  ## Other repositories   each change that belongs in another repository (a config repo, a shared library); every
                          bullet needs the person's decision (do it in this task, or a follow-up task); "- none" if none
packets/DESIGN.md
  ## Simplest option      a table, one row per mechanism the design adds or changes:
                          | mechanism | simplest way | chosen | why not the simplest |
                          the simplest way is config only, then an edit of the existing class, then a new class;
                          a row whose chosen way is not the simplest needs the reason
  ## Kept at a cost       each place where keeping today's behaviour exactly costs new code (a wrapper, a filter, a
                          resolver, an alias, a fallback chain); every bullet needs the person's decision; "- none"
  ## Settings of each service   service-consolidation only: a table of what each service configured on its own
                          (pools, dialect, names, timeouts) and where it goes; no key falls back to another service's

  PRO-001  a required section is missing or empty                                                   BLOCK
  PRO-002  a Simplest option row chose more than the simplest way and gives no reason               BLOCK
  PRO-003  a Kept at a cost or Other repositories bullet has no decision                            BLOCK
"""
from __future__ import annotations

import re
from pathlib import Path

from .result import BLOCK, Result

SINCE = (1, 7, 0)
NONE = re.compile(r"(?i)^(none|n/?a|-)\b")


def applies(doc: dict) -> bool:
    parts = []
    for piece in str(doc.get("adlc_version") or "0").split(".")[:3]:
        try:
            parts.append(int(re.match(r"\d+", piece).group()))
        except (AttributeError, ValueError):
            parts.append(0)
    return tuple((parts + [0, 0, 0])[:3]) >= SINCE


def section(text: str, title: str) -> str | None:
    m = re.search(rf"(?mi)^##\s+{re.escape(title)}\s*$\n(.*?)(?=^##\s|\Z)", text, re.S)
    return m.group(1).strip() if m else None


def bullets(body: str) -> list[str]:
    return [ln.strip()[2:].strip() for ln in body.splitlines() if ln.strip().startswith(("- ", "* "))]


def rows(body: str) -> list[list[str]]:
    out = []
    for ln in body.splitlines():
        s = ln.strip()
        if not s.startswith("|") or re.fullmatch(r"\|[\s:|-]+\|?", s):
            continue
        out.append([c.strip() for c in s.strip("|").split("|")])
    return out[1:] if out else []                              # the first row is the header


def _decided(doc: dict, item: str) -> bool:
    said = " ".join(f"{d.get('key', '')} {d.get('value', '')}" for d in doc.get("decisions") or []).lower()
    return item.lower() in said


def _need(text: str, title: str, path: Path, res: Result, hint: str) -> str | None:
    body = section(text, title)
    if not body:
        res.add("PRO-001", BLOCK, f"{path.name}: no '## {title}' section", path=str(path), remediation=hint)
        return None
    return body


def _decisions(doc: dict, body: str, title: str, path: Path, res: Result) -> None:
    for b in bullets(body):
        if NONE.match(b) or _decided(doc, b):
            continue
        res.add("PRO-003", BLOCK, f"{path.name} '{title}': no decision for: {b[:120]}", path=str(path),
                remediation="ask the person; record it: adlc decision add --key <the bullet> --value <their answer> "
                            "--by <person>")


def check_impact(path: Path, doc: dict, res: Result) -> None:
    if not applies(doc) or not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    _need(text, "Prior art", path, res,
          "cite how the same change was done before here (earlier merge commits, upstream branches, the config "
          "repository), or write 'none found:' and where you looked")
    body = _need(text, "Other repositories", path, res,
                 "list changes that belong in another repository (config repo, shared library), or '- none'")
    if body:
        _decisions(doc, body, "Other repositories", path, res)


def check_design(path: Path, doc: dict, res: Result) -> None:
    if not applies(doc) or not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    body = _need(text, "Simplest option", path, res,
                 "| mechanism | simplest way | chosen | why not the simplest |, one row per mechanism: config only, "
                 "then an edit of the existing class, then a new class")
    if body is not None:
        table = rows(body)
        if not table:
            res.add("PRO-001", BLOCK, f"{path.name}: '## Simplest option' has no rows", path=str(path))
        for r in table:
            r = (r + ["", "", "", ""])[:4]
            if r[1].lower() != r[2].lower() and not r[3] and not NONE.match(r[2] or "-"):
                res.add("PRO-002", BLOCK, f"{path.name}: {r[0]}: chose '{r[2]}' over '{r[1]}' with no reason",
                        path=str(path), remediation="say why the simpler way does not work, or choose it")
    body = _need(text, "Kept at a cost", path, res,
                 "each place where keeping today's behaviour costs new code, as a bullet for the person; or '- none'")
    if body:
        _decisions(doc, body, "Kept at a cost", path, res)
    if (doc.get("task_type") or "") == "service-consolidation":
        body = _need(text, "Settings of each service", path, res,
                     "| service | setting | its value standalone | key in the merged app |: pools, dialect, names, "
                     "timeouts; one key per service, no fallback to another service's key")
        if body is not None and not rows(body):
            res.add("PRO-001", BLOCK, f"{path.name}: '## Settings of each service' has no rows", path=str(path))
