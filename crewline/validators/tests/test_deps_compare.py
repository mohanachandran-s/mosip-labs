"""I82: `crewline deps compare` blocks only on a HIGH/CRITICAL finding the base scan does not have. B162: a
service-consolidation changes the poms, so IMPLEMENTATION_REVIEW needs the dependency-security record."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from crewline import capabilities, packets

ROOT = Path(__file__).resolve().parents[2]


def _trivy(path: Path, vulns: list[tuple[str, str, str]]) -> str:
    doc = {"Results": [{"Target": "app.jar", "Vulnerabilities": [
        {"VulnerabilityID": i, "PkgName": p, "Severity": s} for i, p, s in vulns]}]}
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


def test_only_new_high_findings_block(tmp_path):
    base = _trivy(tmp_path / "base.json", [("CVE-1", "a", "HIGH"), ("CVE-2", "b", "CRITICAL"), ("CVE-3", "c", "LOW")])
    same = _trivy(tmp_path / "same.json", [("CVE-1", "a", "HIGH"), ("CVE-4", "d", "MEDIUM")])
    res = capabilities.deps_compare(base, same)
    assert not [f for f in res.findings if f.rule_id == "DEP-011"]
    assert "fixed 1" in [f for f in res.findings if f.rule_id == "DEP-012"][0].message
    worse = _trivy(tmp_path / "worse.json", [("CVE-1", "a", "HIGH"), ("CVE-9", "e", "CRITICAL")])
    res = capabilities.deps_compare(base, worse)
    assert [f.message for f in res.findings if f.rule_id == "DEP-011"] == ["new CRITICAL CVE-9 in e (not in the base scan)"]


def test_owasp_report_and_unreadable_input(tmp_path):
    def owasp(p, vulns):
        p.write_text(json.dumps({"dependencies": [{"fileName": "x.jar", "vulnerabilities": [
            {"name": n, "severity": s} for n, s in vulns]}]}), encoding="utf-8")
        return str(p)
    res = capabilities.deps_compare(owasp(tmp_path / "b.json", []), owasp(tmp_path / "n.json", [("CVE-7", "High")]))
    assert any(f.rule_id == "DEP-011" for f in res.findings)
    res = capabilities.deps_compare(str(tmp_path / "missing.json"), str(tmp_path / "n.json"))
    assert res.status != "PASS"


def test_consolidation_needs_the_dependency_record():
    assert "service-consolidation" in packets.DEPSEC_TYPES
    wf = yaml.safe_load((ROOT / "core" / "workflows" / "service-consolidation.yaml").read_text(encoding="utf-8"))
    assert "dependency_security" in wf["required_gates"]
    yaml.safe_load((ROOT / "core" / "quality-gates.yaml").read_text(encoding="utf-8"))
    yaml.safe_load((ROOT / "core" / "tools.yaml").read_text(encoding="utf-8"))
