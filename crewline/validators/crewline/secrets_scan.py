"""Secret scan. Prefers an installed `gitleaks`; falls back to built-in patterns.

Secret values are NEVER printed or returned: findings carry the rule, location and a short
SHA-256 fingerprint so a human can locate the value without it entering model context.

Not a credential (SEC-005 skips it): a `mosip.role.*` key, or a value that is only a comma-separated list of upper-case
role names (`PARTNER_ADMIN,POLICYMANAGER`); role lists bound with @ConfigurationProperties are not secrets.
Lines: with `lines`, only those line numbers of a file are scored (the `secrets` gate passes the lines a change added).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .result import BLOCK, WARN, Result

# A value that is a framework placeholder is not a secret: $TOKEN$, {{hbs}}, ${env}, empty.
PLACEHOLDER = re.compile(
    r"^\s*(\$[A-Za-z_][A-Za-z0-9_]*|\$[A-Za-z0-9_:]+\$|\{\{.*\}\}|\$\{.*\}|<.*>|"
    r"process\.env\.[A-Za-z0-9_.]+|os\.environ(?:\.[A-Za-z0-9_]+|\[[^\]]+\])|"
    r"local-dummy-\S+|\"?\"?|changeme|xxx+)\s*$", re.I)
KEYSTORE_EXT = {".p12", ".pfx", ".jks", ".keystore"}
PATTERNS = [
    ("SEC-001", "private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("SEC-002", "AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("SEC-003", "GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("SEC-004", "JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("SEC-005", "credential assignment",
     re.compile(r"(?i)\b([a-z0-9_.\-]*(?:secret|password|passwd|pwd|api[_-]?key|client[_-]?secret|access[_-]?token))\b"
                r"\s*[:=]\s*(?P<val>[^\s#]+)")),
]
ROLE_KEY = re.compile(r"(?i)^mosip\.role\.")
ROLE_LIST = re.compile(r"^[A-Z][A-Z0-9_]*(?:\s*,\s*[A-Z][A-Z0-9_]*)+,?$")
TEXT_EXT = {".yml", ".yaml", ".properties", ".json", ".hbs", ".xml", ".java", ".md", ".txt", ".env", ".sh", ".py", ".ts", ".js"}


def _fp(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]


FP = re.compile(r"^(?:sha256:)?[0-9a-f]{10}$")


def _allow_entries(base: Path, allowlist: str | None, ignored: list[str] | None = None) -> set[str]:
    """Allow-list entries, one per line, `#` starts a comment. Three forms (B93):

      sha256:<fp>   # reason          the value, wherever it is
      <path>        # reason          every finding in that file
      <path> sha256:<fp> [reason]     the value in that file only (the form reviewed lists used before)

    A line that fits none of them is reported back through `ignored` instead of being dropped silently.
    """
    found: set[str] = set()
    paths = [base / ".crewline" / "secrets-allow.txt"]
    if allowlist:
        paths.append(Path(allowlist))
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            item = line.split("#", 1)[0].strip().replace("\\", "/")
            if not item:
                continue
            tokens = item.split()
            if len(tokens) == 1:
                found.add(tokens[0])
            elif FP.match(tokens[1]):
                found.add(f"{tokens[0]}|{tokens[1].removeprefix('sha256:')}")
            elif FP.match(tokens[0]):
                found.add(tokens[0])                # `sha256:<fp> reason` without the `#`
            elif ignored is not None:
                ignored.append(f"{p.name}:{n}")
    return found


def _allowed(rel: str, fingerprint: str, allow: set[str]) -> bool:
    rel = rel.replace("\\", "/")
    if rel in allow or fingerprint in allow or f"sha256:{fingerprint}" in allow:
        return True
    for item in allow:
        if "|" in item:
            path, fp = item.split("|", 1)
            if fp == fingerprint and (rel == path or rel.endswith("/" + path)):
                return True
        elif rel == item or rel.endswith("/" + item):
            return True
    return False


def _dummy(base: Path) -> re.Pattern[str] | None:
    try:
        from .workspace import module_config
        raw = module_config(base).get("dummy_value_pattern")
    except Exception:
        return None
    if not raw:
        return None
    try:
        return re.compile(str(raw))
    except re.error:
        return None


def _role_list(m: re.Match) -> bool:
    rest = m.string[m.start("val"):].split("#", 1)[0].strip().strip("'\"")       # `A, B` has a space: read to line end
    return bool(ROLE_KEY.match(m.group(1)) or ROLE_LIST.match(rest))


def _builtin(files: list[Path], base_dir: Path, res: Result, allow: set[str], dummy: re.Pattern[str] | None,
             only: dict[str, set[int]] | None = None) -> None:
    for p in files:
        if p.suffix.lower() not in TEXT_EXT or not p.is_file():
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        rel = p.relative_to(base_dir).as_posix() if p.is_relative_to(base_dir) else str(p)
        keep = only.get(rel) if only is not None else None
        for n, line in enumerate(lines, 1):
            if keep is not None and n not in keep:
                continue
            for rule, label, pat in PATTERNS:
                for m in pat.finditer(line):
                    val = m.groupdict().get("val") or m.group(0)
                    bare = val.strip("'\"")
                    if rule == "SEC-005" and (PLACEHOLDER.match(val) or PLACEHOLDER.match(bare)
                                              or bare.startswith("$") or "process.env" in bare or "os.environ" in bare
                                              or "(" in bare or len(bare) < 6
                                              or (dummy is not None and (dummy.search(bare) or dummy.search(val)))
                                              or _role_list(m)):
                        continue
                    fp = _fp(val)
                    if _allowed(rel, fp, allow):
                        continue
                    res.add(rule, BLOCK, f"possible {label}", path=rel, line=n,
                            evidence=f"sha256:{fp}",
                            remediation="remove the value, rotate it if it was ever committed, "
                                        "and follow the incident procedure")


def run(paths: list[str], base_dir: str = ".", use_gitleaks: bool = True, allowlist: str | None = None,
        lines: dict[str, set[int]] | None = None) -> Result:
    """`lines`: repo-relative path -> line numbers to score (None: every line)."""
    base = Path(base_dir).resolve()
    res = Result("secrets", inputs={"paths": len(paths), "engine": "builtin", "allowlist": allowlist or ""})
    ignored: list[str] = []
    allow = _allow_entries(base, allowlist, ignored)
    for where in ignored:
        res.add("SEC-009", WARN, f"allow-list line ignored ({where}): use `sha256:<fp>  # reason`, "
                "`<path>  # reason`, or `<path> sha256:<fp> reason`", path=where.split(":", 1)[0])
    dummy = _dummy(base)
    files = []
    for raw in paths:
        p = (base / raw).resolve()
        files.extend(sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [p])
    exe = shutil.which("gitleaks") if use_gitleaks else None
    if exe:
        res.inputs["engine"] = "gitleaks"
        res.inputs["dummy_pattern"] = "not applied by gitleaks"
        with tempfile.TemporaryDirectory() as td:
            report = Path(td, "r.json")
            for f in files:
                subprocess.run([exe, "detect", "--no-git", "--redact", "-s", str(f), "-r", str(report),
                                "--report-format", "json", "--exit-code", "0"], capture_output=True)
                if report.exists():
                    for item in json.loads(report.read_text() or "[]"):
                        rel = f.relative_to(base).as_posix() if f.is_relative_to(base) else str(f)
                        fingerprint = str(item.get("Fingerprint") or "")
                        keep = lines.get(rel) if lines is not None else None
                        if keep is not None and item.get("StartLine") not in keep:
                            continue
                        if _allowed(rel, fingerprint, allow):
                            continue
                        res.add("SEC-GL", BLOCK, f"gitleaks: {item.get('RuleID')}", path=rel,
                                line=item.get("StartLine"), evidence=f"fingerprint:{fingerprint[-10:]}")
    else:
        _builtin(files, base, res, allow, dummy, lines)
    for f in files:
        if f.suffix.lower() not in KEYSTORE_EXT or not f.is_file():
            continue
        try:
            data = f.read_bytes()
        except OSError:
            continue
        magic = data[:4]
        if magic[:2] == b"\x30\x82" or magic == b"\xfe\xed\xfe\xed":
            rel = f.relative_to(base).as_posix() if f.is_relative_to(base) else str(f)
            fingerprint = _fp(data.hex())
            if _allowed(rel, fingerprint, allow):
                continue
            res.add("SEC-006", BLOCK, "binary keystore may contain a private key", path=rel,
                    evidence=f"sha256:{fingerprint}",
                    remediation="keep keystores out of the repo, or allow-list a test path by fingerprint")
    for f in files:
        rel = f.relative_to(base).as_posix() if f.is_relative_to(base) else str(f)
        name = rel.lower()
        if not (name.endswith("dockerfile") or "/dockerfile" in name or name.startswith("helm/") or "/helm/" in name):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            continue
        for line in text.splitlines():
            packaged = bool(re.search(r"\b(?:copy|add)\b", line) or ".files.get" in line or ".files.glob" in line)
            if packaged and any(ext in line for ext in KEYSTORE_EXT):
                res.add("SEC-008", BLOCK, "a keystore path is packaged by a Dockerfile or Helm chart", path=rel,
                        remediation="do not COPY a .p12, .pfx, .jks, or .keystore into an image or chart")
                break
    return res.finish()
