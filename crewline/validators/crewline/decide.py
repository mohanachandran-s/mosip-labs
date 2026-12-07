"""`crewline decide`: one decision, one command (S53, I55).

A person's decision often needs several records: known limitations, a decision, an exception or two, an approval.
Typed one by one that was ~20 commands for two tasks, and each was a chance to mistype or to approve without reading.
The decision goes in one YAML file; without --apply the command records it on a copy and prints exactly what would be
written; with --apply it records all of it or none of it. Only a person runs it (APR-003, MAN-010), as for each record.

    by: <person>                       # who decided; every record carries this name
    source: chat 2026-12-03            # where they said it
    limitations:                       # each becomes a known limitation the person accepted (limitation add --by)
      - {id: KL-1, text: ..., refs: [evidence/review.md], follow_up: MOSIP-1}
    decisions:
      - {key: fresh_context_review_F-5, value: accepted ...}
    exceptions:                        # gate exceptions (approval add --exception)
      - {gate: dependency_security, reason: ..., scope: ..., follow_up: MOSIP-1}
      - {gate: token_budget, reason: ..., budget_limit: 60000000, no_follow_up: spend decision}
    defer:                             # gates a later task verifies instead (DEF-001 holds that task to it)
      to: MOSIP-1
      gates: [build, unit_tests, system_tests]
      reason: one combined run at the end of MOSIP-1
    rules:                             # a finding a person accepts (approval add --rule), read by the gate
      - {rule: PKG-001, target: local-dev-setup/**, reason: ..., ac: AC-1}
    approvals:
      - {for: commit_pr, reason: ..., scope: ...}

  DEC-001  the file does not parse or a field is missing                                   BLOCK
  DEC-002  one record would be refused; nothing is written                                 BLOCK
  DEC-003  preview: what --apply would record                                              INFO
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import yaml

from . import records
from .result import BLOCK, INFO, Result


def _steps(data: dict, by: str, source: str) -> list[tuple[str, callable]]:
    steps: list[tuple[str, callable]] = []
    for lim in data.get("limitations") or []:
        refs = lim.get("refs") or ([lim["ref"]] if lim.get("ref") else None)
        steps.append((f"limitation {lim.get('id')}: {lim.get('text')} (follow-up {lim.get('follow_up') or lim.get('no_follow_up')})",
                      lambda p, l=lim, r=refs: records.limitation_add(p, str(l.get("id") or ""), l.get("text"), r,
                                                                      l.get("follow_up"), l.get("no_follow_up"), by)))
    for dec in data.get("decisions") or []:
        steps.append((f"decision {dec.get('key')} = {dec.get('value')}",
                      lambda p, d=dec: records.decision_add(p, str(d.get("key") or ""), str(d.get("value") or ""), by,
                                                            str(d.get("source") or source))))
    for exc in data.get("exceptions") or []:
        steps.append((f"exception on {exc.get('gate')}: {exc.get('reason')} (follow-up {exc.get('follow_up') or exc.get('no_follow_up')})",
                      lambda p, e=exc: records.approval_add(p, "gate_exception", by, str(e.get("reason") or ""),
                                                            str(e.get("scope") or e.get("gate") or ""), e.get("gate"), True,
                                                            e.get("follow_up"), e.get("no_follow_up"), e.get("evidence"),
                                                            budget_limit=e.get("budget_limit"))))
    d = data.get("defer") or {}
    if d:
        steps.append((f"defer {', '.join(d.get('gates') or [])} to {d.get('to')}: {d.get('reason')}",
                      lambda p: records.defer_gates(p, list(d.get("gates") or []), str(d.get("to") or ""), by,
                                                    str(d.get("reason") or ""))))
    for rule in data.get("rules") or []:
        if str(rule.get("rule") or "").upper() == "TIN-009":
            # B136: an approvals.yaml rule never clears TIN-009 (only a person's test_change approval does), so
            # MOSIP-45835 recorded two TIN-009 rules, saw PASS, and test_integrity still blocked. The file is the
            # person's decision either way: record the approval it means.
            steps.append((f"approval test_change on {rule.get('target')} (TIN-009 is cleared by a test_change "
                          f"approval, not a rule): {rule.get('reason')}",
                          lambda p, r=rule: records.approval_add(p, "test_change", by, str(r.get("reason") or ""),
                                                                 str(r.get("target") or ""))))
            continue
        steps.append((f"rule approval {rule.get('rule')} on {rule.get('target')}: {rule.get('reason')}",
                      lambda p, r=rule: _add_rule(p, r, by)))
    for apr in data.get("approvals") or []:
        steps.append((f"approval {apr.get('for')}: {apr.get('reason')}",
                      lambda p, a=apr: records.approval_add(p, str(a.get("for") or ""), by, str(a.get("reason") or ""),
                                                            str(a.get("scope") or ""), targets=a.get("targets"))))
    return steps


def _add_rule(manifest_path: str, rule: dict, by: str) -> Result:
    from .expected_diff import add_rule
    return add_rule(str(Path(manifest_path).parent / "approvals.yaml"), str(rule.get("rule") or ""),
                    str(rule.get("target") or ""), by, str(rule.get("reason") or ""), rule.get("ac"))


def _run_all(path: str, steps) -> list[tuple[str, Result]]:
    out = []
    for label, step in steps:
        one = step(path)
        out.append((label, one))
        if one.status != "PASS":
            break
    return out


def run(manifest_path: str, decision_file: str, apply: bool = False) -> Result:
    res = Result("decide", inputs={"manifest": manifest_path, "file": decision_file, "apply": apply})
    try:
        data = yaml.safe_load(Path(decision_file).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        res.add("DEC-001", BLOCK, f"decision file: {e}")
        return res.finish()
    by, source = str(data.get("by") or "").strip(), str(data.get("source") or "").strip()
    if not isinstance(data, dict) or not by:
        res.add("DEC-001", BLOCK, "the file names the person who decided: `by: <name>`")
        return res.finish()
    if os.environ.get("CREWLINE_SUBAGENT") == "1" or records._is_agent(by):
        res.add("APR-003", BLOCK, "a decision is recorded only by the person, from their own terminal")
        return res.finish()
    steps = _steps(data, by, source or "decide")
    if not steps:
        res.add("DEC-001", BLOCK, "nothing to record: limitations, decisions, exceptions, defer, rules or approvals")
        return res.finish()

    # Every record is made on a copy first: a refusal anywhere means nothing is written.
    task = Path(manifest_path).resolve()
    with tempfile.TemporaryDirectory() as td:
        copy_dir = Path(td) / "tasks" / task.parent.name
        copy_dir.mkdir(parents=True)
        for f in (task, task.with_name(task.name + ".sha256"), task.with_name("approvals.yaml")):
            if f.is_file():
                shutil.copy2(f, copy_dir / f.name)
        trial = _run_all(str(copy_dir / task.name), steps)
    bad = [(label, one) for label, one in trial if one.status != "PASS"]
    if bad:
        label, one = bad[0]
        why = "; ".join(f"{f.rule_id} {f.message}" for f in one.findings if f.severity == BLOCK) or one.summary
        res.add("DEC-002", BLOCK, f"would be refused, so nothing is written: {label}: {why}")
        return res.finish()
    if not apply:
        for label, _ in steps:
            res.add("DEC-003", INFO, label)
        res.finish()
        res.summary = f"preview of {len(steps)} record(s) by {by}; nothing written. Run again with --apply to record them"
        return res

    from .audit import append, restore, snapshot
    saved = snapshot([task, task.with_name(task.name + ".sha256"), task.with_name("approvals.yaml")])
    done = _run_all(str(task), steps)
    if any(one.status != "PASS" for _, one in done):
        restore(saved)
        try:
            append(str(task), "record", "decide rolled back: a record was refused after the preview passed")
        except OSError:
            pass
        label, one = next((x for x in done if x[1].status != "PASS"))
        res.add("DEC-002", BLOCK, f"refused, everything rolled back: {label}: {one.summary}")
        return res.finish()
    for label, _ in steps:
        res.add("REC-002", INFO, label)
    res.finish()
    res.summary = f"recorded {len(steps)} record(s) by {by}"
    return res
