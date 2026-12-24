"""Expected-result / assertion change detector (Plan §23.2, Blueprint §6.1).

Compares the working tree against a base ref. Every finding is BLOCK unless an approval record
covers it. Approvals live in the task workspace, never in the module repo:

    approvals:
      - rule_id: EXP-001
        target: preReg/createPrereg/createPrereg.yml::Prereg_CreatePrereg_All_Valid_Smoke_sid_pos
        approver: <name>
        reason: <approved requirement change, with story key>
        timestamp: 2026-10-27T10:00:00Z

Rules
  EXP-001  `output` changed
  EXP-002  `outputTemplate` changed
  EXP-003  assertion relaxed: checkErrorsOnlyInResponse / checkOnlyStatusCodeInResponse turned on
  EXP-004  expected value replaced by $IGNORE$
  EXP-005  case removed
  EXP-006  uniqueIdentifier changed for the same case name (identity churn)
  EXP-007  result template (*Result.hbs / error.hbs) changed
  EXP-008  case added to testCaseSkippedList.txt
  EXP-009  role changed (can turn an auth-negative case into a positive one)
  EXP-012  an approval in force covers no finding (its target names nothing this diff reports)   WARN
  EXP-013  a folder is removed wholly: the one approval line per rule (`--target <folder>/`) that covers it  INFO

B123: a target may name the file from the repository or module root (api-test/src/main/resources/pms/a.yml);
it covers the finding whose path it ends with at a folder boundary (pms/a.yml).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from .apitestrig import Module
from .result import BLOCK, INFO, WARN, Result

RELAX_FLAGS = ("checkErrorsOnlyInResponse", "checkOnlyStatusCodeInResponse")


def _covers(target, f) -> bool:
    """True when an approval target names this finding: exactly, or as a longer path ending in it (B123)."""
    target = str(target or "").replace("\\", "/").strip()
    if not target:
        return False
    for mine in (f.evidence, f.path):
        mine = str(mine or "").replace("\\", "/")
        if mine and (target == mine or target.endswith("/" + mine)):
            return True
    return False


FOLDER_RULES = ("EXP-005", "EXP-007")


def _folder_covers(target, f, resources: Path) -> bool:
    """B226: a target ending in `/` (or `/**`) covers the case-removed and template findings under a folder that is
    gone from the working tree. REVIEW-ROUND-2 deleted the syncdata rig (agreed point C2): 58 BLOCKs in 14 files, one
    approval per file. Only a deleted folder: a folder approval cannot hide a relaxed case in a file that is still there."""
    raw = str(target or "").replace("\\", "/").strip()
    if f.rule_id not in FOLDER_RULES or not (raw.endswith("/") or raw.endswith("/**")):
        return False
    folder = raw[:-3] if raw.endswith("/**") else raw.rstrip("/")
    parts = str(f.path or "").replace("\\", "/").split("/")[:-1]
    for i in range(1, len(parts) + 1):
        prefix = "/".join(parts[:i])
        if (folder == prefix or folder.endswith("/" + prefix)) and not (resources / prefix).exists():
            return True
    return False


def removed_folders(findings, resources: Path) -> dict[str, int]:
    """The top folders of EXP-005/EXP-007 findings that are wholly gone, with their finding counts."""
    out: dict[str, int] = {}
    for f in findings:
        if f.rule_id not in FOLDER_RULES:
            continue
        parts = str(f.path or "").replace("\\", "/").split("/")[:-1]
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            if not (resources / prefix).exists():
                out[prefix] = out.get(prefix, 0) + 1
                break
    return out


def _truthy(v) -> bool:
    return str(v).strip().lower() == "true"


def _json_or_none(s):
    try:
        return json.loads(re.sub(r"\$[A-Z0-9_:]+\$", '"__tok__"', s or ""))
    except (ValueError, TypeError):
        return None


def _ignored_fields(before: str, after: str) -> list[str]:
    """Fields whose expected value became $IGNORE$."""
    pat = re.compile(r'"([^"]+)"\s*:\s*"?([^",}\n]*)')
    b = dict(pat.findall(before or ""))
    a = dict(pat.findall(after or ""))
    return [k for k, v in a.items() if v.strip() == "$IGNORE$" and k in b and b[k].strip() != "$IGNORE$"]


def _pair(before: dict, after: dict) -> tuple[list[tuple], set]:
    """Match cases by (yml, name), then by uniqueIdentifier. A name-only change is a rename, not a removal."""
    used: set = set()
    rows: list[tuple] = []
    for key, b in before.items():
        a = after.get(key)
        if a is not None:
            rows.append((key, b, a, False))
            used.add(key)
            continue
        uid = str(b.uid or "").strip().lower()
        match = None
        if uid:
            for akey, cand in after.items():
                if akey in used or akey[0] != key[0]:
                    continue
                if str(cand.uid or "").strip().lower() == uid:
                    match = (akey, cand)
                    break
        if match:
            rows.append((key, b, match[1], match[0][1] != key[1]))
            used.add(match[0])
        else:
            rows.append((key, b, None, False))
    return rows, used


def load_approvals(path: str | None) -> list[dict]:
    if not path:
        return []
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"approvals file does not parse: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("approvals") or [], list):
        raise ValueError("approvals file must be a mapping with an approvals list")
    rows = data.get("approvals") or []
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("each approval must be a mapping")
    return rows


def add_rule(path: str, rule_id: str, target: str, approver: str, reason: str, ac_id: str | None = None) -> Result:
    """Append one rule approval to approvals.yaml. A file that does not parse is left untouched."""
    import os
    from .result import BLOCK, Result
    from .records import _is_agent
    if _is_agent(approver):
        res = Result("approval-rule", inputs={"file": path, "rule_id": rule_id, "target": target})
        res.add("MAN-010", BLOCK, f"{approver!r} is an agent: a person approves a finding")
        return res.finish()
    if os.environ.get("ADLC_SUBAGENT") == "1":
        res = Result("approval-rule", inputs={"file": path, "rule_id": rule_id, "target": target})
        res.add("APR-003", BLOCK, "an approval is recorded only from a human terminal",
                remediation="the person runs adlc approval add; a subagent cannot record it, even with a quoted answer")
        return res.finish()
    p = Path(path)
    try:
        existing = load_approvals(str(p)) if p.is_file() else []
    except (OSError, ValueError) as e:
        return Result("approval-rule", status="FAIL", summary=str(e))
    row = {"rule_id": rule_id, "target": target, "approver": approver, "reason": reason, "status": "APPROVED"}
    if ac_id:
        row["ac_id"] = ac_id
    same = [i for i, r in enumerate(existing) if r.get("rule_id") == rule_id and r.get("target") == target]
    if same:
        # the same rule on the same target is re-recorded (e.g. to add --ac): replace it, keep what it said (B96)
        old = existing[same[-1]]
        row["replaces"] = {k: old[k] for k in ("approver", "reason", "ac_id") if k in old}
        existing[same[-1]] = row
        for i in reversed(same[:-1]):
            existing.pop(i)
    else:
        existing.append(row)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump({"approvals": existing}, sort_keys=False), encoding="utf-8")
    res = Result("approval-rule", inputs={"file": str(p), "rule_id": rule_id, "target": target})
    res.summary = f"recorded {rule_id} for {target} in {p.name}"
    return res.finish()


def run(module: Module, base: str, approvals_file: str | None = None) -> Result:
    res = Result("expected-result-diff", inputs={"module_root": str(module.root), "base": base})
    try:
        before = {(c.yml, c.name): c for c in module.base_cases(base)}
        changed = module.changed_paths(base)
    except Exception as e:  # git missing, bad ref, not a repo
        return Result.not_run("expected-result-diff", f"cannot read base '{base}': {e}")
    after = {(c.yml, c.name): c for c in module.cases()}
    for rel, msg in {**module.base_parse_errors, **module.parse_errors}.items():
        touched = rel in changed
        res.add("YAML-PARSE", BLOCK if touched else WARN,
                f"YAML does not parse{'' if touched else ' (not touched; its cases are not diffed)'}: {msg}", path=rel)
    # An empty base next to a populated working tree means the paths are wrong, not that every
    # case is new. Never let that read as PASS.
    if not before and after:
        return Result.not_run("expected-result-diff",
                              f"base '{base}' has no testcase YAML under {module.resources_git_prefix()} "
                              f"while the working tree has {len(after)} case(s); check --module-root/profile")
    res.inputs["base_cases"] = len(before)
    res.inputs["working_cases"] = len(after)

    paired, used = _pair(before, after)
    for key, b, a, renamed in paired:
        target = f"{key[0]}::{key[1]}"
        if a is None:
            res.add("EXP-005", BLOCK, "case removed", path=key[0], line=b.line, evidence=target,
                    remediation="removing a case needs approval; its matrix row must become 🟡 not_automated")
            continue
        if renamed:
            same = {k: v for k, v in b.fields.items() if k != "testCaseName"} == {
                k: v for k, v in a.fields.items() if k != "testCaseName"}
            if same and (b.fields.get("output") or "") == (a.fields.get("output") or ""):
                res.add("EXP-010", WARN, f"case renamed {b.name} -> {a.name}", path=a.yml, line=a.line,
                        evidence=f"{a.yml}::{a.name}")
                continue
        at = dict(path=a.yml, line=a.line, evidence=target)
        bf, af = b.fields, a.fields
        if (bf.get("output") or "") != (af.get("output") or ""):
            if _json_or_none(bf.get("output")) != _json_or_none(af.get("output")) or \
                    _json_or_none(bf.get("output")) is None:
                res.add("EXP-001", BLOCK, "expected output changed", **at)
            for fld in _ignored_fields(bf.get("output"), af.get("output")):
                res.add("EXP-004", BLOCK, f"expected value of '{fld}' replaced by $IGNORE$", **at)
        if bf.get("outputTemplate") != af.get("outputTemplate"):
            res.add("EXP-002", BLOCK, f"outputTemplate {bf.get('outputTemplate')} -> {af.get('outputTemplate')}", **at)
        for flag in RELAX_FLAGS:
            if _truthy(af.get(flag)) and not _truthy(bf.get(flag)):
                res.add("EXP-003", BLOCK, f"assertion relaxed: {flag} turned on", **at)
        if bf.get("uniqueIdentifier") != af.get("uniqueIdentifier"):
            res.add("EXP-006", BLOCK, f"uniqueIdentifier {bf.get('uniqueIdentifier')} -> {af.get('uniqueIdentifier')}",
                    remediation="IDs are stable; matrix rows reference them", **at)
        if bf.get("role") != af.get("role"):
            res.add("EXP-009", WARN, f"role {bf.get('role')} -> {af.get('role')}", **at)

    for rel in changed:
        name = Path(rel).name
        if name.endswith("Result.hbs") or name.lower() == "error.hbs":
            res.add("EXP-007", BLOCK, "result template changed", path=rel, evidence=rel)
        if name == "testCaseSkippedList.txt":
            try:
                old = set(module.read_base(base, rel).split())
            except Exception:
                old = set()
            new = set((module.resources / rel).read_text(encoding="utf-8").split()) if (module.resources / rel).exists() else set()
            for skipped in sorted(new - old):
                res.add("EXP-008", BLOCK, f"case added to skip list: {skipped}", path=rel, evidence=skipped)

    try:
        approvals = load_approvals(approvals_file)
    except (OSError, ValueError) as e:
        res.add("EXP-011", BLOCK, str(e), path=approvals_file or "")
        return res.finish()
    findings = list(res.findings)
    for appr in approvals:
        if str(appr.get("status", "")).upper().startswith(("SUPERSEDED", "REVOKED")):
            continue  # a withdrawn approval never covers a finding
        if not str(appr.get("rule_id", "")).startswith("EXP-"):
            continue
        hit = False
        for f in findings:
            if f.rule_id == appr.get("rule_id") and (_covers(appr.get("target"), f)
                                                     or _folder_covers(appr.get("target"), f, module.resources)) \
                    and appr.get("approver") and appr.get("reason"):
                f.approved_by = appr["approver"]
                hit = True
        if not hit:
            same = [f for f in findings if f.rule_id == appr.get("rule_id")]
            want = f"; this diff reports {appr.get('rule_id')} at: " + ", ".join(
                sorted({str(f.evidence or f.path) for f in same})[:5]) if same else ""
            res.add("EXP-012", WARN, f"approval {appr.get('rule_id')} {appr.get('target')!r} covers no finding{want}",
                    path=approvals_file or "",
                    remediation="the target is the finding's `<yml>::<case name>` or its file path as reported")
    gone = removed_folders([f for f in res.findings if not getattr(f, "approved_by", None)], module.resources)
    if gone:
        tid = Path(approvals_file).parent.name if approvals_file else "<task>"
        for folder, n in sorted(gone.items()):
            rules = sorted({f.rule_id for f in res.findings if f.rule_id in FOLDER_RULES
                            and str(f.path or "").replace("\\", "/").startswith(folder + "/")})
            lines = " ; ".join(f'adlc approval add --id {tid} --rule {r} --target {folder}/ --approver "<person>" '
                               f'--reason "<why the folder is removed>"' for r in rules)
            res.add("EXP-013", INFO, f"{folder}/ is removed wholly ({n} finding(s)): one line per rule covers it: {lines}",
                    path=folder)
    res.inputs["changed_paths"] = len(changed)
    return res.finish()
