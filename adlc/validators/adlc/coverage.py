"""Wrapper around the team's existing CoverageCli `check` (apitest-commons). Commons-first: this is
the authoritative check for duplicate/missing uniqueIdentifier, verb mismatch, orphan cases,
traceability rows, Story keys, unreachable/unmapped endpoints and stale generated reports.

The wrapper only runs it and normalises the outcome; it never re-implements a gap type.

  COV-010  this commons has no CoverageCli                                                  NOT_RUN
  COV-011  the module has no coverage matrix (<module-root>/src/main/resources/coverage)    NOT_RUN
  COV-012  CoverageCli init / sync exited non-zero                                           BLOCK
  COV-013  init without the user's recorded choice (approval coverage_decision, reason create)  BLOCK
COV-010/011 are a user decision, never the agent's: create the matrix (`--action init`), update it (`--action sync`,
then fill the rows), or skip with an attributed exception on deterministic_validation that names a follow-up ticket.
A check with open gaps is FAIL: update the rows (`--action sync`), never baseline a new gap.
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


ACTIONS = {"check", "init", "sync"}
DECIDE = ("ask the user, then record the answer (`adlc approval add --for coverage_decision --reason "
          "<create|update|skip>`): create the matrix (`adlc coverage --action init --manifest <m>`), update it "
          "(`--action sync`, then fill the rows), or skip with `adlc approval add --exception --gate "
          "deterministic_validation --scope <api-test path> --follow-up <ticket> --for-repo` (I159: later tasks that "
          "change nothing under that path are covered too, until the follow-up lands)")


def matrix_dir(module_root: str) -> Path:
    return Path(module_root) / "src" / "main" / "resources" / "coverage"


def _decision(rule: str, reason: str, **inputs) -> Result:
    res = Result.not_run("coverage-matrix", reason, **inputs)
    res.add(rule, INFO, reason, remediation=DECIDE)
    return res


def user_chose_create(manifest_path: str | None) -> bool:
    import json
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8")) if manifest_path else {}
    except (OSError, ValueError):
        return False
    return any(a.get("action") == "coverage_decision" and "create" in str(a.get("reason", "")).lower()
               and a.get("approver") for a in doc.get("approvals") or [])


def has_cli(commons_dir: str) -> bool:
    return any(Path(commons_dir).glob("**/apirig/coverage/CoverageCli.*"))


def _from_jar(res: Result, commons_jar: str, module_root: str, module_code: str, extra_args: str,
              action: str = "check") -> Result:
    """Run CoverageCli from a built jar. The jar's sha256 is the commons version on the record."""
    jar = Path(commons_jar)
    if not jar.is_file():
        return Result.not_run("coverage-matrix", f"--commons-jar {commons_jar} is not a file")
    res.inputs["commons_sha256"] = hashlib.sha256(jar.read_bytes()).hexdigest()
    res.inputs["commons_version"] = jar.name
    java = shutil.which("java") or shutil.which("java.exe")
    if not java:
        return Result.not_run("coverage-matrix", "java not found on PATH", **res.inputs)
    args = [action] + (["--keys"] if action == "check" else []) + ["--module-root", str(Path(module_root).resolve()),
                                                                   "--module-code", module_code]
    args += extra_args.split() if action == "check" else []
    p = subprocess.run([java, "-cp", str(jar.resolve()), "io.mosip.testrig.apirig.coverage.CoverageCli", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return _parsed(res, p, action)


def _parsed(res: Result, p: subprocess.CompletedProcess, action: str = "check") -> Result:
    out = (p.stdout or "") + (p.stderr or "")
    m = SUMMARY.search(out)
    res.inputs["exit_code"] = p.returncode
    res.inputs["output_tail"] = out[-2000:]
    if action != "check":                      # init / sync write the matrix; the gate is the check that follows
        if p.returncode:
            res.add("COV-012", BLOCK, f"CoverageCli {action} failed (exit {p.returncode}); see output_tail")
        res.summary = f"CoverageCli {action} exit {p.returncode}; run --action check next"
        return res.finish()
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
        extra_args: str = "--require-app-source", commons_jar: str | None = None, action: str = "check",
        manifest_path: str | None = None) -> Result:
    """`action`: check (read-only gap report), init (create the matrix: bootstrap + scaffold), sync (update it)."""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {sorted(ACTIONS)}")
    res = Result("coverage-matrix", inputs={"commons_dir": commons_dir, "module_root": module_root,
                                            "module_code": module_code, "commons_jar": commons_jar or "",
                                            "action": action})
    if action == "init" and not user_chose_create(manifest_path):
        res.add("COV-013", BLOCK, "creating a coverage matrix writes a file per subject: the user decides, not the agent",
                remediation=DECIDE)
        return res.finish()
    if not commons_jar and not has_cli(commons_dir):
        return _decision("COV-010", NO_CLI.format(where=commons_dir), **res.inputs)
    if commons_jar and Path(commons_jar).is_file():            # the record names the commons even when nothing runs
        res.inputs["commons_sha256"] = hashlib.sha256(Path(commons_jar).read_bytes()).hexdigest()
        res.inputs["commons_version"] = Path(commons_jar).name
    if action != "init" and not matrix_dir(module_root).is_dir():
        return _decision("COV-011", f"no coverage matrix at {matrix_dir(module_root)}: the module has never been set up "
                                    "for CoverageCli", **res.inputs)
    if commons_jar:
        return _from_jar(res, commons_jar, module_root, module_code, extra_args, action)
    mvn = shutil.which("mvn") or shutil.which("mvn.cmd")
    if not mvn:
        return Result.not_run("coverage-matrix", "maven not found on PATH")
    common = ["-q", "-Dgpg.skip=true", "-Dmaven.gitcommitid.skip=true"] + (["-o"] if offline else [])
    keys = " --keys" if action == "check" else ""
    args = (f"{action}{keys} --module-root {_quote(str(Path(module_root).resolve()))} --module-code {_quote(module_code)} "
            f"{extra_args if action == 'check' else ''}").strip()
    try:
        subprocess.run([mvn, *common, "compile"], cwd=commons_dir, check=True, capture_output=True, text=True)
        p = subprocess.run([mvn, *common, "org.codehaus.mojo:exec-maven-plugin:3.1.0:java",
                            f"-Dexec.mainClass={CLI_CLASS}", f"-Dexec.args={args}"],
                           cwd=commons_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.CalledProcessError as e:
        return Result.not_run("coverage-matrix", f"commons compile failed: {(e.stderr or e.stdout)[-400:]}")
    return _parsed(res, p, action)
