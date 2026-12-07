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
SKIP = {"target", "node_modules", ".git", "build", ".crewline-work"}


def walk(root: Path, suffixes: tuple[str, ...] | None = None, keep_target: bool = False):
    """Files of the repository at `root`, pruned while walking (B101): build output, the task workspace
    (`.crewline-work`, which holds other tasks' worktrees and evidence), and any checkout nested inside the repository
    (a directory with its own `.git`) are not part of this repository's code."""
    import os
    skip = SKIP - ({"target"} if keep_target else set())
    for here, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in skip and not (Path(here, d, ".git").exists())]
        for name in files:
            if suffixes is None or name.lower().endswith(suffixes):
                yield Path(here, name)
URL_PATH = re.compile(r"(?:new File|Paths\.get|Path\.of|FileInputStream)\s*\([^)]*(?:getPath\s*\(|https?:)")
EXIT_OK = re.compile(r"catch\s*\([^)]*\)\s*\{[^}]*System\.exit\s*\(\s*0\s*\)", re.S)
HANDLER = re.compile(r"@ExceptionHandler\s*\(([^)]*)\)")
CRED = re.compile(r"(?i)\b([a-z0-9_.\-]*(?:secret|password|passwd|pwd|api[_-]?key))\b[ \t]*[:=][ \t]*(\S*)")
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
    for path in walk(root, (".java", ".kt", ".yaml", ".yml", ".properties", ".xml")):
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
        res.add("API-001", BLOCK, f"cannot read dependency policy {policy_path}")
        return
    poms = []
    for path in walk(root, ("pom.xml",)):
        if path.name != "pom.xml":
            continue
        poms.append(path.read_text(encoding="utf-8", errors="replace"))
    java = "\n".join(text for name, text in texts if name.endswith(".java"))

    def seen(artifact: str) -> int:
        return max((_major(pom, artifact) for pom in poms), default=-1)

    for row in policy.get("symbols") or []:
        symbol, artifact = row.get("symbol") or "", row.get("artifact") or ""
        major = int(row.get("when_major_at_least") or 0)
        found = seen(artifact)
        if symbol and symbol in java and found >= major > 0:
            res.add("API-001", BLOCK, f"{artifact} {found}.x but source still references {symbol}",
                    remediation=row.get("message") or "move the source to the API this major provides")
    for row in policy.get("eol") or []:
        artifact = row.get("artifact") or ""
        majors = {int(m) for m in row.get("majors") or []}
        found = seen(artifact)
        if found in majors and f"eol:{artifact}" not in decisions:
            res.add("EOL-001", BLOCK, f"{artifact} major {found} is end of life and has no decision",
                    remediation=f"record decision eol:{artifact}, or move off that major")


def _major(pom: str, artifact: str) -> int:
    """Major of this artifact inside its own dependency block. A ${property} resolves in this pom only."""
    if not artifact:
        return -1
    props = {key: value.strip() for key, value in re.findall(r"<([^<>/\s]+)>\s*([^<]+)\s*</\1>", pom)}
    for block in re.findall(r"<dependency>\s*([\s\S]*?)\s*</dependency>", pom):
        if not re.search(rf"<artifactId>\s*{re.escape(artifact)}\s*</artifactId>", block):
            continue
        ver = re.search(r"<version>\s*([^<]+)\s*</version>", block)
        if not ver:
            return -1
        raw = ver.group(1).strip()
        named = re.fullmatch(r"\$\{([^}]+)\}", raw)
        if named:
            raw = props.get(named.group(1), "")
        number = re.match(r"(\d+)", raw.strip())
        return int(number.group(1)) if number else -1
    return -1


def _handler_bodies(text: str):
    """Each @ExceptionHandler and only the method body that follows it."""
    for match in HANDLER.finditer(text):
        start = text.find("{", match.end())
        if start < 0:
            continue
        depth = 0
        for index in range(start, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    yield match.group(1), text[start:index + 1]
                    break


def _auth(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if not name.endswith(".java"):
            continue
        if re.search(r"JWTDecodeException|getTokenIssuer|MalformedJwt|empty token", text) and not re.search(r"401|UNAUTHORIZED", text):
            res.add("AUTH-001", BLOCK, f"{name}: token failure is not mapped to 401",
                    remediation="malformed, empty, and undecodable tokens answer 401, not 500")
        for exc, body in _handler_bodies(text):
            if re.search(r"(?i)auth|token|credential|jwt", exc) and re.search(r"HttpStatus\.OK|\.ok\(|\b200\b", body):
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
            value = match.group(2).strip()
            if not value:
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            if PLACEHOLDER.match(value):
                continue
            res.add("PKG-001", BLOCK, f"{name}: credential {match.group(1)} is in a packaged file",
                    remediation="inject it at run time; do not compile it into the jar")
            break


def _empty_keys(texts: list[tuple[str, str]], res: Result) -> None:
    for name, text in texts:
        if not name.endswith((".properties", ".yml", ".yaml")):
            continue
        for match in EMPTY_KEY.finditer(text):
            nxt = text[match.end():]
            if name.endswith((".yml", ".yaml")) and nxt.startswith("\n") and nxt[1:2] in (" ", "\t"):
                continue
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
