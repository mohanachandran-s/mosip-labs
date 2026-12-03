"""Controller advice order, role-key config, endpoint oracle, and report claims.

  ADV-001  lists every @ControllerAdvice and its @Order                                          INFO
  ADV-002  a changed advice sets @Order and no evidence file contains both 401 and 403           BLOCK
  ROLE-001 a controller calls authorizedRoles.getX() and the test config has no non-empty value  BLOCK
  ROLE-002 per-test HTTP status differs between the base record and the branch record            BLOCK
  ORC-001  endpoint oracle was read from the named ref, not the working tree                     INFO
  RPT-001  a report claim has no run record beside it                                             BLOCK
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from .gitio import git
from .practice import walk
from .result import BLOCK, INFO, Result

ADVICE = re.compile(r"@ControllerAdvice")
ORDER = re.compile(r"@Order\s*\(\s*([^)]+)\)")
ROLE = re.compile(r"authorizedRoles\.get([A-Za-z0-9_]+)\s*\(")
MAPPING = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping(?:\s*\(\s*\"([^\"]*)\")?")
CLAIM = re.compile(r"(?i)\b(works on|supports|implemented)\b")


def run(repo: str, evidence: str | None = None) -> Result:
    res = Result("http-contract", inputs={"repo": repo})
    root = Path(repo)
    if not root.is_dir():
        return Result.not_run("http-contract", f"{repo} is not a directory")
    advices = _advices(root)
    for row in advices:
        res.add("ADV-001", INFO, f"{row['file']}: @ControllerAdvice order {row['order'] or 'none'}")
    if any(row["order"] and row["order"] != "bytecode" for row in advices) and not _has_status_evidence(evidence):
        res.add("ADV-002", BLOCK, "an advice sets @Order; record a 401 and a 403 with the real security filter chain",
                remediation="keep the status lines in evidence/*.json")
    missing = _missing_roles(root)
    if missing:
        res.add("ROLE-001", BLOCK, "authorizedRoles keys with no test-config value: " + ", ".join(missing),
                remediation="set each key in src/test application properties or yaml")
    differed = _status_diff(evidence)
    if differed:
        res.add("ROLE-002", BLOCK, "HTTP status changed vs base: " + ", ".join(differed[:8]))
    return res.finish()


def endpoints(repo: str, ref: str, out: str) -> Result:
    """Read mappings from `git show <ref>:<file>`, and record that ref. The working tree is not the source."""
    res = Result("oracle-endpoints", inputs={"repo": repo, "ref": ref})
    try:
        resolved = git(repo, "rev-parse", ref).strip()
        names = git(repo, "ls-tree", "-r", "--name-only", resolved).splitlines()
    except (RuntimeError, OSError) as e:
        return Result.not_run("oracle-endpoints", str(e))
    rows = []
    for name in names:
        if not name.endswith(".java"):
            continue
        try:
            text = git(repo, "show", f"{resolved}:{name}")
        except (RuntimeError, OSError):
            continue
        for match in MAPPING.finditer(text):
            rows.append({"file": name, "verb": match.group(1), "path": match.group(2) or ""})
    dest = Path(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"ref": resolved, "endpoints": rows}, indent=2) + "\n", encoding="utf-8")
    res.add("ORC-001", INFO, f"{len(rows)} endpoint(s) from {resolved[:12]}, written to {dest.name}")
    return res.finish()


def report_claims(report: str) -> Result:
    res = Result("report-check", inputs={"report": report})
    path = Path(report)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        return Result.not_run("report-check", str(e))
    for index, line in enumerate(lines):
        if not CLAIM.search(line):
            continue
        window = " ".join(lines[index:index + 2])
        if _linked_record(path.parent, window):
            continue
        res.add("RPT-001", BLOCK, f"line {index + 1} claims a capability with no run record",
                remediation="put evidence/<record>.json on the same line")
    if not any(f.rule_id == "RPT-001" for f in res.findings):
        res.add("RPT-001", INFO, "every claim on this report points at a run record")
    return res.finish()


def _advices(root: Path) -> list[dict]:
    rows = []
    for path in walk(root, (".java",)):
        if "target" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if not ADVICE.search(text):
            continue
        order = ORDER.search(text)
        rows.append({"file": path.relative_to(root).as_posix(), "order": order.group(1).strip() if order else ""})
    for jar in walk(root, (".jar",), keep_target=True):
        if "target" in jar.parts:
            continue
        try:
            with zipfile.ZipFile(jar) as zf:
                for name in zf.namelist():
                    if name.endswith("Advice.class"):
                        rows.append({"file": f"{jar.name}:{name}", "order": "bytecode"})
        except (OSError, zipfile.BadZipFile):
            continue
    return rows


def _has_status_evidence(evidence: str | None) -> bool:
    if not evidence or not Path(evidence).is_dir():
        return False
    for path in Path(evidence).glob("*.json"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"(?<!\d)401(?!\d)", text) and re.search(r"(?<!\d)403(?!\d)", text):
            return True
    return False


def _missing_roles(root: Path) -> list[str]:
    keys = set()
    for path in walk(root, (".java",)):
        if "target" in path.parts:
            continue
        keys.update(ROLE.findall(path.read_text(encoding="utf-8", errors="replace")))
    if not keys:
        return []
    config = []
    for path in walk(root, (".properties", ".yml", ".yaml")):
        if "target" in path.parts:
            continue
        if "test" not in path.as_posix().lower():
            continue
        config.append(path.read_text(encoding="utf-8", errors="replace"))
    blob = "\n".join(config)
    missing = []
    for key in sorted(keys):
        match = re.search(rf"(?m)^{re.escape(key)}[ \t]*[:=][ \t]*(\S*)", blob)
        if not match or not match.group(1).strip():
            missing.append(key)
    return missing


def _status_diff(evidence: str | None) -> list[str]:
    if not evidence:
        return []
    base, branch = Path(evidence) / "http-status-base.json", Path(evidence) / "http-status-branch.json"
    try:
        left = json.loads(base.read_text(encoding="utf-8"))
        right = json.loads(branch.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(left, dict) or not isinstance(right, dict):
        return []
    return [name for name in sorted(set(left) | set(right)) if left.get(name) != right.get(name)]


def _linked_record(folder: Path, text: str) -> bool:
    for token in re.findall(r"[\w./\\-]+\.json", text):
        candidate = Path(token)
        if not candidate.is_absolute():
            candidate = folder / candidate
        if candidate.is_file():
            return True
    return False
