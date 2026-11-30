"""Issue #143 (MOSIP-45834, partner-management-services refactor on Crewline 0.8.7): SEC-005 on role-list keys and on
lines the change did not add, gate exceptions that were recorded but never honoured, and coverage on a path with a space."""
import json
import subprocess
from pathlib import Path

from crewline import coverage, gates, manifest, records, secrets_scan

HUMAN = {"approver": "mohan", "reason": "TestRig skipped by the user", "scope": "s", "timestamp": "2026-11-30T00:00:00Z"}
ROLE_LINE = "mosip.role.pms.getpartnersapikey=PARTNER_ADMIN,POLICYMANAGER,PARTNERMANAGER\n"
SECRET_LINE = "db.password=Sup3rS3cretValue\n"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-q", "-m", "c")
    return git(repo, "rev-parse", "HEAD").strip()


def ids(res, blocking_only=True):
    return {f.rule_id for f in res.findings if not (blocking_only and f.approved_by)}


# --- 1. SEC-005: role lists are not credentials; only added lines count; reviewed allowlist ---------------------

def test_sec005_skips_role_lists_but_not_credentials(tmp_path):
    (tmp_path / "a.properties").write_text(
        ROLE_LINE + "getpartnersapikey: PARTNER_ADMIN, PARTNERMANAGER\n" + SECRET_LINE, encoding="utf-8")
    res = secrets_scan.run(["a.properties"], str(tmp_path), use_gitleaks=False)
    assert [(f.rule_id, f.line) for f in res.findings] == [("SEC-005", 3)]


def test_sec005_single_role_value_on_a_role_key_is_skipped(tmp_path):
    (tmp_path / "a.properties").write_text("mosip.role.pms.postapikey=PARTNER_ADMIN\n", encoding="utf-8")
    assert secrets_scan.run(["a.properties"], str(tmp_path), use_gitleaks=False).status == "PASS"


def _repo(tmp_path):
    r = tmp_path / "svc"
    (r / "src").mkdir(parents=True)
    git(tmp_path, "init", "-q", str(r))
    (r / "src/app.properties").write_text(SECRET_LINE + "a=1\n", encoding="utf-8")   # pre-existing finding
    return r, commit(r)


def _gate(r, base, tmp_path):
    m = tmp_path / "task-manifest.json"
    m.write_text("{}", encoding="utf-8")
    return gates._secrets(gates.Repo(str(m), {}, {"path": str(r), "baseline_commit": base}))


def test_secrets_gate_scores_only_lines_the_change_added(tmp_path):
    r, base = _repo(tmp_path)
    (r / "src/app.properties").write_text(SECRET_LINE + "a=2\n", encoding="utf-8")
    assert _gate(r, base, tmp_path).status == "PASS"            # the old line is not this change's
    (r / "src/app.properties").write_text(SECRET_LINE + "a=2\napi_key=An0therRealValue\n", encoding="utf-8")
    res = _gate(r, base, tmp_path)
    assert [(f.rule_id, f.line) for f in res.findings] == [("SEC-005", 3)]


def test_secrets_gate_moved_file_is_not_new_but_a_new_file_is(tmp_path):
    r, base = _repo(tmp_path)
    (r / "moved").mkdir()
    git(r, "mv", "src/app.properties", "moved/app.properties")
    assert _gate(r, base, tmp_path).status == "PASS"
    (r / "new.properties").write_text(SECRET_LINE, encoding="utf-8")        # untracked: every line is added
    assert "SEC-005" in ids(_gate(r, base, tmp_path))


def test_secrets_allowlist_by_fingerprint_pins_the_value(tmp_path):
    r, base = _repo(tmp_path)
    (r / "src/app.properties").write_text(SECRET_LINE + "form.pwd=passwordField1\n", encoding="utf-8")
    res = _gate(r, base, tmp_path)
    fp = res.findings[0].evidence.split(":", 1)[1]
    (r / ".crewline").mkdir()
    (r / ".crewline/secrets-allow.txt").write_text(f"sha256:{fp}  # a form field name, reviewed by mohan\n",
                                                   encoding="utf-8")
    assert _gate(r, base, tmp_path).status == "PASS"
    (r / "src/app.properties").write_text(SECRET_LINE + "form.pwd=somethingElse99\n", encoding="utf-8")
    assert _gate(r, base, tmp_path).status == "FAIL"           # a different value on that line is reported again


# --- 2. exceptions: refused where never honoured; honoured on the deterministic_validation guard ---------------

def _doc(**over):
    d = {"task_id": "t", "task_type": "refactor", "risk_tier": "L2", "outcome": "IN_PROGRESS", "current_state": "IMPLEMENTATION",
         "gates": [], "approvals": [], "exceptions": []}
    d.update(over)
    return d


def test_exception_on_secrets_is_refused_with_what_to_do(tmp_path):
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps(_doc()), encoding="utf-8")
    before = m.read_text(encoding="utf-8")
    res = records.approval_add(str(m), "gate_exception", "mohan", "moved code", "secrets", gate="secrets", exception=True)
    assert "REC-006" in ids(res) and "secrets-allow.txt" in res.findings[0].message
    assert m.read_text(encoding="utf-8") == before


GUARD = {"gate": "deterministic_validation", "eq": "PASS"}


def test_deterministic_validation_waiver_needs_follow_up_and_secrets_pass():
    exc = {"action": "gate_exception", "gate": "deterministic_validation", **HUMAN}
    gates_ = [{"gate": "deterministic_validation", "status": "NOT_RUN"}, {"gate": "secrets", "status": "PASS"}]
    assert not manifest.Ctx(_doc(gates=gates_, exceptions=[exc])).holds(GUARD)[0]          # no follow-up
    exc["follow_up"] = "MOSIP-45836"
    assert manifest.Ctx(_doc(gates=gates_, exceptions=[exc])).holds(GUARD)[0]
    gates_[1]["status"] = "FAIL"
    ok, why = manifest.Ctx(_doc(gates=gates_, exceptions=[exc])).holds(GUARD)
    assert not ok and "secrets" in why


# --- 3. coverage: one token for a path with a space; a commons without CoverageCli says so ----------------------

def test_coverage_quotes_a_path_with_a_space():
    assert coverage._quote(r"D:\Microservice merge\pms") == r"'D:\Microservice merge\pms'"
    assert coverage._quote(r"D:\plain\pms") == r"D:\plain\pms"
    assert coverage._quote("D:\\it's here") == '"D:\\it\'s here"'


def test_coverage_names_a_commons_without_coverage_cli(tmp_path):
    res = coverage.run(str(tmp_path), str(tmp_path), "pms")
    assert res.status == "NOT_RUN" and "1.8.0-SNAPSHOT" in res.summary


# --- coverage: no matrix / no CLI is the user's decision; init only on a recorded "create" -----------------------

def _commons_with_cli(tmp_path):
    c = tmp_path / "commons/src/main/java/io/mosip/testrig/apirig/coverage"
    c.mkdir(parents=True)
    (c / "CoverageCli.java").write_text("class CoverageCli {}", encoding="utf-8")
    return tmp_path / "commons"


def test_coverage_without_a_matrix_asks_the_user(tmp_path):
    mod = tmp_path / "api-test"
    mod.mkdir()
    res = coverage.run(str(_commons_with_cli(tmp_path)), str(mod), "PMS")
    assert res.status == "NOT_RUN" and [f.rule_id for f in res.findings] == ["COV-011"]
    assert "--action init" in res.findings[0].remediation and "deterministic_validation" in res.findings[0].remediation


def test_coverage_init_needs_the_users_create_decision(tmp_path):
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps(_doc()), encoding="utf-8")
    res = coverage.run(str(tmp_path), str(tmp_path), "PMS", action="init", manifest_path=str(m))
    assert "COV-013" in ids(res) and res.status == "FAIL"
    m.write_text(json.dumps(_doc(approvals=[{"action": "coverage_decision", **HUMAN, "reason": "create: new module"}])),
                 encoding="utf-8")
    res = coverage.run(str(tmp_path), str(tmp_path), "PMS", action="init", manifest_path=str(m))
    assert "COV-013" not in ids(res) and "COV-010" in ids(res)          # past the decision; this commons has no CLI
