"""Generic checks learned from failures that are not specific to one module.

  SMK-001  a smoke case depends on a producer that is not itself smoke
  PTH-001  a filesystem path is built from a URL or from URL.getPath()
  API-001  source calls a symbol a declared dependency major removed (core/dependency-policy.yaml)
  EOL-001  a declared dependency is an end-of-life major and has no decision
  AUTH-001 a token parser does not map failure to 401
  AUTH-002 an exception handler maps an auth failure to HTTP 200
  RUN-001  a catch block exits 0, so setup failures look like a green run
  TST-001  a web test only asserts success, so a stub that is never called still passes
  PKG-001  a credential literal sits in a file that is packaged (not a test resource)
  CFG-003  a secret, password, or role key is present with an empty value
  LOG-001  an info log records a request body or a client address
  ACT-001  actuator restart or refresh is exposed, or every endpoint is exposed
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from .result import BLOCK, INFO, Result

CORE = Path(__file__).resolve().parents[2]
SKIP = {"target", "node_modules", ".git", "build"}
URL_PATH = re.compile(r"(?:new File|Paths\.get|Path\.of|FileInputStream)\s*\([^)]*(?:getPath\s*\(|https?:)")
EXIT_OK = re.compile(r"catch\s*\([^)]*\)\s*\{[^}]*System\.exit\s*\(\s*0\s*\)", re.S)
HANDLER = re.compile(r"@ExceptionHandler\s*\(([^)]*)\)([\s\S]{0,600})")
CRED = re.compile(r"(?i)\b([a-z0-9_.\-]*(?:secret|password|passwd|pwd|api[_-]?key))\b\s*[:=]\s*(\S+)")
EMPTY_KEY = re.compile(r"(?im)^([A-Za-z0-9_.\-]*(?:secret|password|role)[A-Za-z0-9_.\-]*)\s*[:=]\s*$")
INFO_PII = re.compile(r"(?i)(?:log|logger)\.info\s*\([^)]*(?:getInputStream|getReader|getRemoteAddr|request body|getBody)")
ACTUATOR = re.compile(r"(?i)exposure\.include\s*[:=]\s*(\S+)")
PLACEHOLDER = re.compile(r"^(\$\{.*\}|changeme|xxx+|<.*>)$", re.I)


def run(repo: str, decisions: list[str] | None = None, policy: str | None = None) -> Result:
    res = Result("practice", inputs={"repo": repo})
    root = Path(repo)
    if not root.is_dir():
        return Result.not_run("practice", f"{repo} is not a directory")
    texts = _files(root)
    _smoke(texts, res)
    _paths(texts, res)
    _dependencies(root, texts, set(decisions or []), Path(policy) if policy else CORE / "core" / "dependency-policy.yaml", res)
    _auth(texts, res)
    _runners(texts, res)
    _web_tests(texts, res)
    _packaged_secrets(texts, res)
    _empty_keys(texts, res)
    _logging(texts, res)
    _actuator(texts, res)
    if not any(f.severity == BLOCK for f in res.findings):
        res.add("PRC-001", INFO, "no generic practice finding")
    return res.finish()


def _files(root: Path) -> list[tuple[str, str]]:
    out = []
    for path in root.rglob("*"):
        if not path.is_file() or SKIP & set(path.parts):
            continue
        if path.suffix.lower() not in {".java", ".kt", ".yaml", ".yml", ".properties", ".xml"}:
            continue
        try:
            out.append((path.relative_to(root).as_posix(), path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return out


def _cases(text: str) -> list[tuple[str, bool, list[str]]]:
    found = []
    for part in re.split(r"\n---\n", text):
        ident = re.search(r"(?m)^(?:uniqueIdentifier|id):\s*[\"']?([^\"'\s]+)", part)
        if not ident:
            continue
        deps = []
        block = re.search(r"(?ms)^(?:dependsOn|producers):\s*(.+?)(?:\n\S|\Z)", part)
        if block:
            deps = re.findall(r"[A-Za-z0-9_.:-]+", block.group(1))
            deps = [d for d in deps if d not in ("-",)]
        found.append((ident.group(1), bool(re.search(r"(?i)\bsmoke\b", part)), deps))
    return found


def _smoke(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        cases = _cases(text)
        smoke_ids = {ident for ident, smoke, _ in cases if smoke}
        for ident, smoke, deps in cases:
            if not smoke:
                continue
            missing = [dep for dep in deps if dep not in smoke_ids and dep != ident]
            if missing:
                res.add("SMK-001", BLOCK, f"{name}: smoke case {ident} depends on {', '.join(missing)} which is not smoke",
                        remediation="tag the producer smoke, or drop it from the smoke run")


def _paths(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if URL_PATH.search(text):
            res.add("PTH-001", BLOCK, f"{name}: a filesystem path is built from a URL or URL.getPath()",
                    remediation="use the URI path (toURI) so a scheme colon is not a directory")


def _dependencies(root: Path, texts: list[tuple[str, str]], decisions: set[str], policy_path: Path, res: Result) -> None:
    try:
        policy = yaml.safe_load(policy_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return
    poms = []
    for path in root.rglob("pom.xml"):
        if SKIP & set(path.parts):
            continue
        poms.append(path.read_text(encoding="utf-8", errors="replace"))
    blob = "\n".join(poms)
    java = "\n".join(text for name, text in texts if name.endswith(".java"))
    for row in policy.get("symbols") or []:
        symbol, artifact = row.get("symbol") or "", row.get("artifact") or ""
        major = int(row.get("when_major_at_least") or 0)
        if symbol and symbol in java and _major(blob, artifact) >= major > 0:
            res.add("API-001", BLOCK, f"{artifact} { _major(blob, artifact) }.x but source still references {symbol}",
                    remediation=row.get("message") or "move the source to the API this major provides")
    for row in policy.get("eol") or []:
        artifact = row.get("artifact") or ""
        majors = {int(m) for m in row.get("majors") or []}
        if _major(blob, artifact) in majors and f"eol:{artifact}" not in decisions:
            res.add("EOL-001", BLOCK, f"{artifact} major {_major(blob, artifact)} is end of life and has no decision",
                    remediation=f"record decision eol:{artifact}, or move off that major")


def _major(pom: str, artifact: str) -> int:
    if not artifact or artifact not in pom:
        return -1
    match = re.search(rf"<artifactId>\s*{re.escape(artifact)}\s*</artifactId>\s*<version>\s*(\d+)", pom)
    if not match:
        match = re.search(rf"<artifactId>\s*{re.escape(artifact)}\s*</artifactId>[\s\S]{{0,200}}<version>\s*(\d+)", pom)
    return int(match.group(1)) if match else -1


def _auth(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if not name.endswith(".java"):
            continue
        if re.search(r"JWTDecodeException|getTokenIssuer|MalformedJwt|empty token", text) and not re.search(r"401|UNAUTHORIZED", text):
            res.add("AUTH-001", BLOCK, f"{name}: token failure is not mapped to 401",
                    remediation="malformed, empty, and undecodable tokens answer 401, not 500")
        for match in HANDLER.finditer(text):
            if re.search(r"(?i)auth|token|credential|jwt", match.group(1)) and re.search(r"HttpStatus\.OK|\.ok\(|\b200\b", match.group(2)):
                res.add("AUTH-002", BLOCK, f"{name}: an auth exception handler returns success",
                        remediation="map that exception to 401 or 403")


def _runners(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if name.endswith(".java") and EXIT_OK.search(text):
            res.add("RUN-001", BLOCK, f"{name}: a catch block exits 0, so a setup failure is a green run",
                    remediation="exit non-zero, or rethrow")


def _web_tests(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if "MockMvc" not in text or "@Mock" not in text or not re.search(r"isOk\s*\(", text):
            continue
        if re.search(r"is(?:4|5)\d\d|isUnauthorized|isForbidden|jsonPath|andReturn", text):
            continue
        res.add("TST-001", BLOCK, f"{name}: the web test only asserts success and stubs a mock",
                remediation="assert the status the handler returns, and wire the mock into the slice")


def _packaged_secrets(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        packaged = "/src/test/" not in f"/{name}" and name.endswith((".properties", ".yml", ".yaml"))
        if not packaged:
            continue
        for match in CRED.finditer(text):
            if PLACEHOLDER.match(match.group(2)):
                continue
            res.add("PKG-001", BLOCK, f"{name}: credential {match.group(1)} is in a packaged file",
                    remediation="inject it at run time; do not compile it into the jar")
            break


def _empty_keys(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if not name.endswith((".properties", ".yml", ".yaml")):
            continue
        for match in EMPTY_KEY.finditer(text):
            res.add("CFG-003", BLOCK, f"{name}: {match.group(1)} has no value, so a bootstrap default is in force",
                    remediation="set the key in the deployed config, or remove the default secret")


def _logging(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if name.endswith(".java") and INFO_PII.search(text):
            res.add("LOG-001", BLOCK, f"{name}: an info log records a request body or a client address",
                    remediation="log a request id at info; keep body and address off the info line")


def _actuator(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        match = ACTUATOR.search(text)
        if not match:
            continue
        value = match.group(1)
        if value.strip() in ("*", "'*'", '"*"') or re.search(r"(?i)restart|refresh", value):
            res.add("ACT-001", BLOCK, f"{name}: actuator exposure includes restart, refresh, or every endpoint",
                    remediation="expose health and info unless a decision names the extra endpoints")
