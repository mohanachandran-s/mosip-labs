"""Local-stack fail-closed check: a compose or boot run must not point at a shared environment.

  STK-001  an effective config URL uses a host other than localhost                         BLOCK
"""
from __future__ import annotations

import re
from pathlib import Path

from .result import BLOCK, Result

LOCAL = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal"}
HOST = re.compile(r"https?://\[?([A-Za-z0-9._:-]+)\]?")
LOCAL_CMD = re.compile(r"(?i)(docker(\.exe)?\s+compose|compose\s+up|spring-boot:run|bootrun)")
NAMES = ("application.properties", "application.yml", "application.yaml", "docker-compose.yml",
         "docker-compose.yaml", ".env")


def local_command(command: list[str]) -> bool:
    return bool(LOCAL_CMD.search(" ".join(command)))


def foreign_hosts(root: str | Path) -> list[str]:
    base = Path(root)
    found = []
    files = []
    for name in NAMES:
        files += list(base.glob(name)) + list(base.glob(f"**/{name}"))
    seen = set()
    for path in files:
        if "target" in path.parts or "node_modules" in path.parts or path in seen:
            continue
        seen.add(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for host in HOST.findall(text):
            host = host.strip("[]")
            if host.count(":") == 1:
                host = host.split(":", 1)[0]
            if host and host.lower() not in LOCAL:
                found.append(f"{path.name}: {host}")
    return found


def check(root: str | Path) -> Result:
    res = Result("run-local", inputs={"root": str(root)})
    hosts = foreign_hosts(root)
    if hosts:
        res.add("STK-001", BLOCK, "local stack config reaches a non-localhost host: " + "; ".join(hosts[:5]),
                remediation="point the compose or application config at localhost, or use an internal-only network")
    return res.finish()
