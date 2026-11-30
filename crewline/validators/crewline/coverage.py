"""Wrapper around the team's existing CoverageCli `check` (apitest-commons). Commons-first: this is
the authoritative check for duplicate/missing uniqueIdentifier, verb mismatch, orphan cases,
traceability rows, Story keys, unreachable/unmapped endpoints and stale generated reports.

The wrapper only runs it and normalises the outcome; it never re-implements a gap type.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

from .result import BLOCK, INFO, Result

CLI_CLASS = "io.mosip.testrig.apirig.coverage.CoverageCli"
NO_CLI = ("CoverageCli is not in this apitest-commons checkout ({where}); it first ships in 1.8.0-SNAPSHOT. "
          "Point --commons-dir at a commons checkout that has it (the module may keep pinning its own version)")


def _quote(arg: str) -> str:
    """One token for exec.args (plexus CommandLineUtils): single quotes survive cmd.exe and Windows argv quoting."""
    if not any(c in arg for c in " \t'\""):
        return arg
    return f"'{arg}'" if "'" not in arg else '"' + arg + '"'


def has_cli(commons_dir: str) -> bool:
    return any(Path(commons_dir).glob("**/apirig/coverage/CoverageCli.*"))


def _from_jar(res: Result, commons_jar: str, module_root: str, module_code: str, extra_args: str) -> Result:
    """Run CoverageCli from a built jar. The jar's sha256 is the commons version on the record."""
    jar = Path(commons_jar)
    if not jar.is_file():
        return Result.not_run("coverage-matrix", f"--commons-jar {commons_jar} is not a file")
    res.inputs["commons_sha256"] = hashlib.sha256(jar.read_bytes()).hexdigest()
    res.inputs["commons_version"] = jar.name
    java = shutil.which("java") or shutil.which("java.exe")
    if not java:
        return Result.not_run("coverage-matrix", "java not found on PATH", **res.inputs)
    args = ["check", "--keys", "--module-root", str(Path(module_root).resolve()), "--module-code", module_code]
    args += extra_args.split()
    p = subprocess.run([java, "-cp", str(jar.resolve()), "io.mosip.testrig.apirig.coverage.CoverageCli", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return _parsed(res, p)


def _parsed(res: Result, p: subprocess.CompletedProcess) -> Result:
    out = (p.stdout or "") + (p.stderr or "")
    m = SUMMARY.search(out)
    res.inputs["exit_code"] = p.returncode
    res.inputs["output_tail"] = out[-2000:]
    if not m and ("ClassNotFoundException" in out or "NoClassDefFoundError" in out) and "CoverageCli" in out:
        where = res.inputs.get("commons_jar") or res.inputs.get("commons_dir", "")
        return Result.not_run("coverage-matrix", NO_CLI.format(where=where), output_tail=out[-1000:])
    if not m:
        return Result.not_run("coverage-matrix", f"could not parse CoverageCli output (exit {p.returncode})",
                              output_tail=out[-1000:], commons_sha256=res.inputs.get("commons_sha256", ""),
                              commons_version=res.inputs.get("commons_version", ""))
    gaps, accepted = int(m.group(1)), int(m.group(2) or 0)
    for line in out.splitlines():
        g = GAP_LINE.match(line)
        if g and "-" in g.group(1) and not line.lstrip().startswith(("check:", "app-source", "pre-registration")):
            res.add(f"COV:{g.group(1)}", BLOCK if p.returncode else INFO, g.group(2).strip())
    if p.returncode and not res.findings:
        res.add("COV:gap", BLOCK, f"{gaps} open gap(s); see output_tail")
    res.summary = f"{gaps} open gap(s), {accepted} accepted by baseline (CoverageCli exit {p.returncode})"
    res.status = "FAIL" if p.returncode else "PASS"
    return res



GAP_LINE = re.compile(r"^\s*([a-z][a-z\-]+)\s+(.+)$")
SUMMARY = re.compile(r"check:\s*(\d+)\s+gap\(s\)(?:,\s*(\d+)\s+accepted by baseline)?")


def run(commons_dir: str, module_root: str, module_code: str, offline: bool = False,
        extra_args: str = "--require-app-source", commons_jar: str | None = None) -> Result:
    res = Result("coverage-matrix", inputs={"commons_dir": commons_dir, "module_root": module_root,
                                            "module_code": module_code, "commons_jar": commons_jar or ""})
    if commons_jar:
        return _from_jar(res, commons_jar, module_root, module_code, extra_args)
    if not has_cli(commons_dir):
        return Result.not_run("coverage-matrix", NO_CLI.format(where=commons_dir))
    mvn = shutil.which("mvn") or shutil.which("mvn.cmd")
    if not mvn:
        return Result.not_run("coverage-matrix", "maven not found on PATH")
    common = ["-q", "-Dgpg.skip=true", "-Dmaven.gitcommitid.skip=true"] + (["-o"] if offline else [])
    args = (f"check --keys --module-root {_quote(str(Path(module_root).resolve()))} --module-code {_quote(module_code)} "
            f"{extra_args}").strip()
    try:
        subprocess.run([mvn, *common, "compile"], cwd=commons_dir, check=True, capture_output=True, text=True)
        p = subprocess.run([mvn, *common, "org.codehaus.mojo:exec-maven-plugin:3.1.0:java",
                            f"-Dexec.mainClass={CLI_CLASS}", f"-Dexec.args={args}"],
                           cwd=commons_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.CalledProcessError as e:
        return Result.not_run("coverage-matrix", f"commons compile failed: {(e.stderr or e.stdout)[-400:]}")
    return _parsed(res, p)
