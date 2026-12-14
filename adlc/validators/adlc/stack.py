"""Local-stack fail-closed check: a compose or boot run must not point at a shared environment.

  STK-001  an effective config URL uses a host other than localhost                         BLOCK

B122: a command that only reads the compose model (`docker compose config`, ps, ls, images, version, port, top,
logs) starts nothing and reaches nothing, so it is not checked. A command that runs a script file is checked by
what the script runs, so a wrapper script no longer hides a `docker compose up`. Comment lines are not config, and a
one-label host that is a service of a compose file in the repository is the internal compose network.

B185: an OpenAPI/Swagger metadata link (`openapi.info.license.url`, `springdoc...contact.url`, terms of service,
external docs) is a link shown in the API page, not an address the service connects to, so its host is not counted.
Server, gateway and every other URL keys are checked as before.
"""
from __future__ import annotations

import re
from pathlib import Path

from .result import BLOCK, Result

LOCAL = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal"}
HOST = re.compile(r"https?://\[?([A-Za-z0-9._:-]+)\]?")
LOCAL_CMD = re.compile(r"(?i)(docker(\.exe)?\s+compose|docker-compose|compose\s+up|spring-boot:run|bootrun)")
COMPOSE = re.compile(r"(?i)\b(?:docker(?:\.exe)?\s+compose|docker-compose)\b([^\n;&|]*)")
READ_ONLY = {"config", "ps", "ls", "images", "version", "port", "top", "logs"}
OTHER_LOCAL = re.compile(r"(?i)(spring-boot:run|bootrun)")
SCRIPT = re.compile(r"(?i)\.(sh|bash|ps1|cmd|bat|py)$")
COMMENT = re.compile(r"^\s*(#|!|//)")
SERVICE = re.compile(r"^[ 	]{2,4}([A-Za-z0-9][A-Za-z0-9_.-]*):\s*$", re.M)
DISPLAY_ONLY = re.compile(
    r"(?i)^\s*(?:openapi|springdoc|swagger|mosip\.openapi)[\w.\-\[\]]*?\."
    r"(?:license|contact|external-?docs|terms-?of-?service)(?:\.url)?\s*[=:]")
NAMES = ("application.properties", "application.yml", "application.yaml", "docker-compose.yml",
         "docker-compose.yaml", ".env")


def _script_text(command: list[str]) -> str:
    """The text of every script file the command runs (B122: a wrapper must not hide what it starts)."""
    parts = []
    for arg in command:
        if SCRIPT.search(arg.strip("'\"")):
            try:
                parts.append(Path(arg.strip("'\"")).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
    return "\n".join(parts)


def _compose_subcommand(tail: str) -> str:
    """The compose subcommand in the text after `docker compose`, skipping global options and their values."""
    words = tail.split()
    i = 0
    while i < len(words):
        w = words[i]
        if w.startswith("-"):
            takes_value = w in ("-f", "--file", "-p", "--project-name", "--profile", "--env-file", "--project-directory",
                                "--ansi", "--progress", "--parallel")
            i += 2 if takes_value and "=" not in w else 1
            continue
        return w.lower()
    return ""


def local_command(command: list[str]) -> bool:
    """True when the command (or a script it runs) can start a local stack."""
    text = " ".join(command) + "\n" + _script_text(command)
    if OTHER_LOCAL.search(text):
        return True
    calls = COMPOSE.findall(text)
    if calls:
        return any(_compose_subcommand(tail) not in READ_ONLY for tail in calls)
    return bool(LOCAL_CMD.search(text))


def foreign_hosts(root: str | Path) -> list[str]:
    base = Path(root)
    found = []
    files = []
    for name in NAMES:
        files += list(base.glob(name)) + list(base.glob(f"**/{name}"))
    services = set()
    for path in files:
        if path.name.startswith("docker-compose"):
            try:
                services |= set(SERVICE.findall(path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
    seen = set()
    for path in files:
        rel = path.relative_to(base).as_posix() if path.is_relative_to(base) else path.as_posix()
        # B122: other tasks' worktrees and copies (.adlc-work) and unit-test resources are not this stack's config
        if (path in seen or {"target", "node_modules", ".git", ".adlc-work"} & set(rel.split("/"))
                or "/src/test/" in f"/{rel}"):
            continue
        seen.add(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = "\n".join(line for line in text.splitlines()
                          if not COMMENT.match(line) and not DISPLAY_ONLY.match(line))
        for host in HOST.findall(text):
            host = host.strip("[]")
            if host.count(":") == 1:
                host = host.split(":", 1)[0]
            if not host or host.lower() in LOCAL or ("." not in host and host in services):
                continue
            found.append(f"{rel}: {host}")
    return found


def check(root: str | Path) -> Result:
    res = Result("run-local", inputs={"root": str(root)})
    hosts = foreign_hosts(root)
    if hosts:
        res.add("STK-001", BLOCK, "local stack config reaches a non-localhost host: " + "; ".join(hosts[:5]),
                remediation="point the compose or application config at localhost, or use an internal-only network")
    return res.finish()
