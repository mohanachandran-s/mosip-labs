"""Checks that a multi-service change needs and the intake commands around them.

  CON-001   service-consolidation is missing a checklist decision (checked leaving DESIGN and at COMMIT_PR)
  CON-002   service-consolidation has no passing compatibility / config-merge / beans evidence
  LRN-001   a local_run decision asks for a local run, and no passing, current evidence/local-run*.json exists
  LRN-002   a local_run decision asks for a local run, and `adlc mocks` blocks on the task repository
  CMP-001   compatibility report written
  CFG-001   a merged key changed and has no decision
  BEAN-001  an injection point resolves to a different bean
  MCK-001   a Keycloak mock misses clients, two JWKS keys, admin endpoints, or error codes
  MCK-002   a mock mapping has no source: citation
  COV-010   a coverage-target request left INTAKE without evidence/coverage-baseline.json
  SPL-001   one request is both a refactor and a dependency upgrade
  SPL-002   the request names several task types
  REF-004   a reference path is missing locally and in the upstream tree
  HELM-001  helm/** changed without evidence/helm-template.json (helm template and ct lint)
  DEP-010   sources jar copied, or the Maven path it was looked up at
  DEP-011   deps compare: the branch scan has a HIGH/CRITICAL finding the base scan does not
  DEP-012   deps compare: counts per side
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from .result import BLOCK, INFO, WARN, Result

CHECKLIST = (
    "helm_ingress", "both_property_sets", "bean_clash", "swagger", "security_advice",
    "scheduler", "dockerfiles", "ci_urls", "api_test_urls", "rollback_charts", "local_run",
    # I109: merging two local stacks dropped PMS's working mocks and stub DBs with no inventory, and the plan said there
    # were no base API-test results although PMS's README recorded 1955/1955: about 2 h to rediscover both.
    "local_stack_inventory", "test_baselines",
)
CONSOLIDATION_EVIDENCE = (("compatibility*.json", "adlc compatibility --repo <merged> --ref <base> --out "
                           "<task>/evidence/compatibility.json --retired <old service name>"),
                          ("config-merge*.json", "adlc config-merge --old <a.properties> --old <b.properties> "
                           "--merged <merged.properties> --out <task>/evidence/config-merge.json"),
                          ("beans*.json", "adlc beans --old <old tree> --merged <merged tree> "
                           "[--decision <Type>] --out <task>/evidence/beans.json"))
NO_LOCAL_RUN = re.compile(r"(?i)^\s*(?:no|none|n/?a|not[\s_-]*(?:needed|required|applicable)|skip)\b")
SCANNERS = ("owasp dependency-check", "osv-scanner", "trivy", "github dependency graph", "sbom")
FIELD = re.compile(r"private\s+(?:final\s+)?([A-Z]\w+)\s+\w+\s*;")
BEAN = re.compile(r"@Bean\b[\s\S]{0,120}?\b([A-Z]\w+)\s+\w+\s*\(")
COMPONENT = re.compile(r"@(?:Component|Service|Configuration)\b[\s\S]{0,80}?class\s+([A-Z]\w+)")


def missing_decisions(doc: dict) -> list[str]:
    if doc.get("task_type") != "service-consolidation":
        return []
    have = {str(row.get("key")) for row in doc.get("decisions") or [] if isinstance(row, dict)}
    return [key for key in CHECKLIST if key not in have]


def consolidation_evidence(evidence: str | Path) -> list[tuple[str, str]]:
    """(problem, remediation) for each analysis a service-consolidation has not recorded, or recorded as failing."""
    folder = Path(evidence)
    gaps = []
    for pattern, command in CONSOLIDATION_EVIDENCE:
        files = sorted(folder.glob(pattern)) if folder.is_dir() else []
        if not files:
            gaps.append((f"no evidence/{pattern}", command))
            continue
        newest: dict[str, tuple[float, Path, dict]] = {}
        for path in files:
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
                when = path.stat().st_mtime
            except (OSError, ValueError):
                gaps.append((f"{path.name} is not readable JSON", command))
                continue
            if not isinstance(rec, dict):
                gaps.append((f"{path.name} is not a record", command))
                continue
            key = _analysed(rec, path)
            if key not in newest or when >= newest[key][0]:
                newest[key] = (when, path, rec)
        for _, path, rec in newest.values():
            status = rec.get("status")
            if status not in (None, "PASS"):          # compatibility.json is a report without a status
                gaps.append((f"{path.name} is {status}: every changed key / bean needs a decision", command))
    return gaps


def _analysed(rec: dict, path: Path) -> str:
    """B182: what a consolidation record analysed (its inputs, without the decisions given). A later record of the same
    analysis replaces an earlier one, as B119 does for gates, so a milestone's superseded FAIL no longer blocks CON-002;
    a record of another module or file still counts on its own. A record without inputs stands alone."""
    inputs = rec.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        return f"file:{path.name}"
    return json.dumps({k: v for k, v in inputs.items() if k not in ("decisions",)}, sort_keys=True, default=str)


def local_run_wanted(doc: dict) -> str:
    """The local_run decision's value when it asks for a local run, else ""."""
    row = next((d for d in doc.get("decisions") or [] if isinstance(d, dict) and d.get("key") == "local_run"), None)
    value = str((row or {}).get("value") or "").strip()
    return "" if not value or NO_LOCAL_RUN.match(value) else value


def local_run_gaps(evidence: str | Path, repos: list[str]) -> list[tuple[str, str, str]]:
    """(rule, problem, remediation) for a local run that is missing, failed, stale, or whose mocks block."""
    from .systest import repo_digest, repo_head
    folder = Path(evidence)
    run_fix = ("adlc run --kind local-run --out <task>/evidence/local-run.json -- <start the merged service with "
               "the local profile and mocks, check health and one call per old context path>")
    records = []
    for path in sorted(folder.glob("local-run*.json")) if folder.is_dir() else []:
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("role") != "baseline":
            records.append((path.name, rec))
    gaps: list[tuple[str, str, str]] = []
    if not records:
        gaps.append(("LRN-001", "no evidence/local-run*.json", run_fix))
    else:
        why = []
        for name, rec in records:
            repo = rec.get("repo") or ""
            if rec.get("exit_code") not in (0, "0"):
                why.append(f"{name} exited {rec.get('exit_code')}")
            elif not rec.get("commit") or repo_head(repo) != rec.get("commit"):
                why.append(f"{name} ran at {str(rec.get('commit'))[:12]}, HEAD is {repo_head(repo)[:12] or 'unknown'}")
            elif rec.get("worktree_digest") and repo_digest(repo) != rec.get("worktree_digest"):
                why.append(f"{name} ran on other uncommitted changes")
            else:
                why = []
                break
        if why:
            gaps.append(("LRN-001", "no passing, current local run: " + "; ".join(why), run_fix))
    for repo in repos:
        for f in mocks(repo).findings:
            if f.severity == BLOCK:
                gaps.append(("LRN-002", f"{Path(repo).name}: {f.message}",
                             "fix the mock files `adlc mocks --repo <repo>` names"))
    return gaps


def coverage_gap(manifest_path: str, doc: dict) -> str:
    blob = json.dumps(doc.get("requirements") or {}).lower()
    if "coverage" not in blob:
        return ""
    proof = Path(manifest_path).parent / "evidence" / "coverage-baseline.json"
    if proof.is_file():
        return ""
    return "a coverage target needs evidence/coverage-baseline.json before leaving INTAKE"


def helm_gap(repo: str, evidence: str) -> str:
    from .gitio import git
    try:
        names = git(repo, "diff", "--name-only", "HEAD")
        names += "\n" + git(repo, "ls-files", "--others", "--exclude-standard")
    except (RuntimeError, OSError):
        return "helm/** could not be listed: git status failed"
    changed = [n.replace("\\", "/") for n in names.splitlines() if n]
    if not any(n.startswith("helm/") or "/helm/" in n for n in changed):
        return ""
    proof = Path(evidence) / "helm-template.json"
    try:
        text = proof.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "helm/** changed: write evidence/helm-template.json from `helm template` and `ct lint`"
    if "helm template" not in text or "ct lint" not in text:
        return "helm-template.json must record both `helm template` and `ct lint`"
    return ""


def compatibility(repo: str, ref: str, out: str, retired: list[str] | None = None) -> Result:
    res = Result("compatibility", inputs={"repo": repo, "ref": ref})
    root = Path(repo)
    from .gitio import git
    try:
        resolved = git(repo, "rev-parse", ref).strip()
    except (RuntimeError, OSError) as e:
        return Result.not_run("compatibility", str(e))
    changed = []
    for path in root.rglob("*"):
        if not path.is_file() or ".git" in path.parts or "target" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        if "openapi" not in rel.lower() and not rel.endswith((".yaml", ".yml")):
            continue
        try:
            old = git(repo, "show", f"{resolved}:{rel}")
        except (RuntimeError, OSError):
            old = ""
        if old != path.read_text(encoding="utf-8", errors="replace"):
            changed.append(rel)
    actuator, services, virtuals = [], [], []
    for path in root.rglob("*"):
        if not path.is_file() or ".git" in path.parts or "target" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "actuator" in text.lower():
            actuator.append(path.relative_to(root).as_posix())
        if re.search(r"(?m)^kind:\s*Service\s*$", text):
            services.append(path.relative_to(root).as_posix())
        if re.search(r"(?m)^kind:\s*VirtualService\s*$", text):
            virtuals.append(path.relative_to(root).as_posix())
    hits = []
    for name in retired or []:
        for path in root.rglob("*"):
            if not path.is_file() or ".git" in path.parts or "target" in path.parts:
                continue
            if name and name in path.read_text(encoding="utf-8", errors="replace"):
                hits.append(f"{name}@{path.relative_to(root).as_posix()}")
    dest = Path(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({
        "ref": resolved, "openapi_or_yaml_changed": changed, "actuator": actuator,
        "services": services, "virtual_services": virtuals, "retired": hits,
    }, indent=2) + "\n", encoding="utf-8")
    res.add("CMP-001", INFO, f"wrote {dest.name} against {resolved[:12]}")
    if hits:
        res.add("CMP-002", WARN, "retired name still mentioned: " + ", ".join(hits[:8]))
    return res.finish()


def _pairs(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or raw.startswith("!"):
            continue
        if "=" in raw:
            key, value = raw.split("=", 1)
        elif ":" in raw:
            key, value = raw.split(":", 1)
        else:
            continue
        out[key.strip()] = value.strip()
    return out


def config_merge(old: list[str], merged: str, decisions: list[str] | None = None) -> Result:
    res = Result("config-merge", inputs={"merged": merged})
    try:
        now = _pairs(Path(merged).read_text(encoding="utf-8"))
        prior = [_pairs(Path(p).read_text(encoding="utf-8")) for p in old]
    except OSError as e:
        return Result.not_run("config-merge", str(e))
    decided = set(decisions or [])
    for key, value in now.items():
        previous = [table[key] for table in prior if key in table]
        if previous and any(item != value for item in previous) and key not in decided:
            res.add("CFG-001", BLOCK, f"{key} changed to {value!r} and has no decision",
                    remediation="adlc decision add --key " + key)
    if not any(f.rule_id == "CFG-001" for f in res.findings):
        res.add("CFG-001", INFO, "every changed key has a decision, or no key changed")
    return res.finish()


def _providers(root: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in root.rglob("*.java"):
        if "target" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in BEAN.finditer(text):
            found.setdefault(match.group(1), set()).add(path.name)
        for match in COMPONENT.finditer(text):
            found.setdefault(match.group(1), set()).add(match.group(1))
    return found


def beans(old: str, merged: str, decisions: list[str] | None = None) -> Result:
    """BEAN-001 per injected type whose providers changed; a type the person decided (--decision <Type>, e.g. the new
    provider is defaultCandidate=false / @Qualifier-only and the old one stays @Primary) is reported as INFO."""
    given = [str(d).strip() for d in decisions or [] if str(d).strip()]
    decided = {d.split("=", 1)[0].strip() for d in given}      # "<Type>" or "<Type>=<why the new provider is right>"
    res = Result("beans", inputs={"old": old, "merged": merged, "decisions": given})
    left, right = _providers(Path(old)), _providers(Path(merged))
    for path in Path(merged).rglob("*.java"):
        if "target" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in FIELD.finditer(text):
            kind = match.group(1)
            if left.get(kind) and right.get(kind) and left[kind] != right[kind]:
                if kind in decided:
                    res.add("BEAN-001", INFO, f"{path.name} {kind} was {sorted(left[kind])} and is "
                                              f"{sorted(right[kind])}: decided")
                else:
                    res.add("BEAN-001", BLOCK, f"{path.name} {kind} was {sorted(left[kind])} and is "
                                               f"{sorted(right[kind])} and has no decision",
                            remediation=f"adlc beans ... --decision \"{kind}=<why every existing injection point still gets the old bean>\"")
    if not any(f.rule_id == "BEAN-001" for f in res.findings):
        res.add("BEAN-001", INFO, "injection points resolve to the same beans")
    return res.finish()


# B169: the task folder holds this check's own evidence (mocks.json, mocks-pre.stdout), which it then flagged as mocks
# without a citation; build output, git internals and installed packages are not the repository's mocks either.
MOCK_SKIP = {"target", ".adlc-work", ".adlc-work", ".git", "node_modules"}


def mocks(repo: str) -> Result:
    res = Result("mocks", inputs={"repo": repo})
    root = Path(repo)
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in MOCK_SKIP]      # never descend into a skipped tree
        for name in filenames:
            p = Path(dirpath) / name
            if "mock" in p.relative_to(root).as_posix().lower():
                files.append(p)
    if not files:
        res.add("MCK-001", INFO, "no mock files")
        return res.finish()
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        if "keycloak" in path.name.lower() or "keycloak" in text.lower():
            missing = [word for word in ("client", "admin", "error") if word not in text.lower()]
            keys = re.findall(r'"kty"\s*:', text)
            if len(keys) < 2:
                missing.append("two JWKS keys")
            if missing:
                res.add("MCK-001", BLOCK, f"{path.name} Keycloak checklist missing: {', '.join(missing)}")
        if re.search(r"(?i)\"request\"", text) and not re.search(r"(?i)\bsource\s*[:=]", text):
            res.add("MCK-002", BLOCK, f"{path.name} mapping has no source: file:line or URL")
    if not any(f.severity == BLOCK for f in res.findings):
        res.add("MCK-001", INFO, f"{len(files)} mock file(s) cite a source")
    return res.finish()


def split_lint(text: str) -> Result:
    res = Result("split", inputs={"chars": len(text)})
    low = text.lower()
    if re.search(r"\brefactor\b", low) and re.search(r"\b(?:upgrade|dependency)\b", low):
        res.add("SPL-001", BLOCK, "refactor and a dependency upgrade are two tasks")
    kinds = [name for name in ("feature", "bug", "refactor", "migration", "incident") if name in low]
    if len(kinds) >= 3 or len(text) > 1500:
        res.add("SPL-002", INFO, "split this request by task type: " + ", ".join(kinds or ["the size"]))
    if not res.findings:
        res.add("SPL-002", INFO, "one task type")
    return res.finish()


def refs_check(paths: list[str], upstream: str | None = None) -> Result:
    res = Result("refs-check", inputs={"count": len(paths)})
    for raw in paths:
        path = Path(raw)
        if path.exists():
            res.add("REF-004", INFO, f"{raw} exists")
            continue
        found = ""
        if upstream:
            for cand in (Path(upstream) / raw, Path(upstream) / path.name):
                if cand.exists():
                    found = str(cand)
                    break
        if found:
            res.add("REF-004", INFO, f"{raw} missing locally; using {found}")
        else:
            res.add("REF-004", BLOCK, f"{raw} does not exist locally or under the upstream tree",
                    remediation="pass --upstream <checkout> or fix the path")
    return res.finish()


def deps_source(gav: str, out: str) -> Result:
    res = Result("deps-source", inputs={"gav": gav})
    parts = gav.split(":")
    if len(parts) != 3:
        return Result.not_run("deps-source", "pass group:artifact:version")
    group, artifact, version = parts
    rel = Path(group.replace(".", "/")) / artifact / version / f"{artifact}-{version}-sources.jar"
    jar = Path.home() / ".m2" / "repository" / rel
    dest = Path(out)
    if not jar.is_file():
        return Result.not_run("deps-source", f"no sources jar at {jar}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(jar, dest)
    res.add("DEP-010", INFO, f"copied {jar.name} to {dest}")
    return res.finish()


def _scan_findings(doc) -> set[tuple[str, str, str]]:
    """(id, package, severity) from a Trivy, OWASP dependency-check or osv-scanner JSON report."""
    out: set[tuple[str, str, str]] = set()
    if not isinstance(doc, dict):
        return out
    for r in doc.get("Results") or []:                       # Trivy
        for v in (r or {}).get("Vulnerabilities") or []:
            out.add((str(v.get("VulnerabilityID")), str(v.get("PkgName")), str(v.get("Severity") or "").upper()))
    for d in doc.get("dependencies") or []:                  # OWASP dependency-check
        for v in (d or {}).get("vulnerabilities") or []:
            out.add((str(v.get("name")), str(d.get("fileName")), str(v.get("severity") or "").upper()))
    for r in doc.get("results") or []:                       # osv-scanner
        for p in (r or {}).get("packages") or []:
            name = str(((p or {}).get("package") or {}).get("name"))
            for v in p.get("vulnerabilities") or []:
                sev = str(((v.get("database_specific") or {}).get("severity")) or "").upper()
                out.add((str(v.get("id")), name, sev))
    return out


def deps_compare(base: str, branch: str, severities: str = "HIGH,CRITICAL") -> Result:
    """DEP-011: the branch scan has a finding at these severities that the base scan does not (I82)."""
    res = Result("deps-compare", inputs={"base": base, "branch": branch, "severity": severities})
    want = {s.strip().upper() for s in severities.split(",") if s.strip()}
    docs = []
    for p in (base, branch):
        try:
            docs.append(json.loads(Path(p).read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as e:
            return Result.not_run("deps-compare", f"cannot read scanner JSON {p}: {e}")
    old, new = (_scan_findings(d) for d in docs)
    old_ids = {(i, pkg) for i, pkg, _ in old}
    added = sorted(f for f in new if f[2] in want and (f[0], f[1]) not in old_ids)
    for vid, pkg, sev in added:
        res.add("DEP-011", BLOCK, f"new {sev} {vid} in {pkg} (not in the base scan)")
    gone = len({(i, p) for i, p, s in old if s in want} - {(i, p) for i, p, _ in new})
    res.add("DEP-012", INFO, f"{severities}: base {sum(1 for f in old if f[2] in want)}, branch "
                             f"{sum(1 for f in new if f[2] in want)}, new {len(added)}, fixed {gone}")
    return res.finish()


def scaffold(dest: str) -> Result:
    res = Result("local-dev", inputs={"dest": dest})
    root = Path(dest) / "local-dev-setup"
    existing = [name for name in ("docker-compose.yml", "application-local.properties", "README.md") if (root / name).is_file()]
    if existing:
        res.add("DEV-001", INFO, f"{root} already has {', '.join(existing)}; left in place")
        return res.finish()
    root.mkdir(parents=True, exist_ok=True)
    (root / "docker-compose.yml").write_text(
        "services:\n  app:\n    image: eclipse-temurin:21-jre\n    ports:\n      - \"127.0.0.1:8080:8080\"\n",
        encoding="utf-8")
    (root / "application-local.properties").write_text("server.address=127.0.0.1\n", encoding="utf-8")
    (root / "README.md").write_text("Module system suite runnable locally. Bind ports to 127.0.0.1 only.\n", encoding="utf-8")
    res.add("DEV-001", INFO, f"wrote {root}")
    return res.finish()


def onboarding_notes(doc: dict, facts: dict) -> list[tuple[str, str, str]]:
    notes = []
    recorded = str(facts.get("dependency_scanner") or "").lower()
    if recorded not in SCANNERS:
        notes.append(("ONB-009", WARN, "record dependency_scanner on discovery: OWASP dependency-check, osv-scanner, trivy, "
                                        "GitHub dependency graph, or SBOM"))
    repos = [Path(r["path"]) for r in (doc.get("scope") or {}).get("repositories") or [] if r.get("path")]
    if repos and not any((p / "local-dev-setup" / "docker-compose.yml").is_file() for p in repos):
        notes.append(("ONB-008", WARN, "onboarding deliverable missing: local-dev-setup/docker-compose.yml "
                                        "(`adlc local-dev --dest <repo>`)"))
    if shutil.which("helm") is None:
        notes.append(("ONB-010", WARN, "helm is not on PATH; a helm/** change needs `helm template` and `ct lint`"))
    return notes
