"""B111: rm -rf of a temp/scratch folder is allowed; everything else stays refused.
B110: a fresh-install DDL script (db_scripts/<db>/ddl) may change when an upgrade script comes with it.
"""
import subprocess

from test_sdlc import ids, svc  # noqa: F401

from crewline import guard, migration

TMP = "C:/Users/me/AppData/Local/Temp/claude/x/scratchpad"


def test_rm_rf_of_a_scratch_folder_is_allowed():
    assert guard._classify_one(f'rm -rf "{TMP}/run"') != "deny_rm"
    assert guard._classify_one(f'S="{TMP}/mig"; rm -rf "$S/run"; mkdir -p "$S/run"') != "deny_rm"
    assert guard._classify_one("rm -rf /tmp/build-1") != "deny_rm"
    assert guard._classify_one(f"Remove-Item -Recurse -Force '{TMP}\\out'") != "deny_rm"


def test_rm_rf_elsewhere_is_still_refused():
    for cmd in ("rm -rf src", "rm -rf .", "rm -rf /d/repo/target", f'rm -rf "$UNSET/run"', f"rm -rf {TMP}/../..",
                f"rm -rf {TMP}/run src", "rm -rf /tmp/*", "rm -rf temp", "Remove-Item -Recurse -Force .\\db_scripts"):
        assert guard._classify_one(cmd) == "deny_rm", cmd


def _commit(repo, msg):
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", msg], cwd=repo, check=True)


def test_fresh_install_ddl_needs_an_upgrade_script(svc):
    ddl = svc / "db_scripts/mosip_x/ddl"
    ddl.mkdir(parents=True, exist_ok=True)
    (ddl / "x-seq.sql").write_text("CREATE SEQUENCE x.job_seq;\n")
    _commit(svc, "ddl")
    (ddl / "x-seq.sql").write_text("CREATE SEQUENCE x.job_instance_seq;\n")
    res = migration.run(str(svc), "HEAD")
    assert res.status == "FAIL" and "MIG-005" in ids(res) and "MIG-002" not in ids(res)
    sql = svc / "db_upgrade_scripts/mosip_x/sql"
    sql.mkdir(parents=True, exist_ok=True)
    (sql / "1.3_to_1.4_upgrade.sql").write_text("ALTER SEQUENCE x.job_seq RENAME TO job_instance_seq;\n")
    (sql / "1.3_to_1.4_rollback.sql").write_text("ALTER SEQUENCE x.job_instance_seq RENAME TO job_seq;\n")
    res = migration.run(str(svc), "HEAD")
    assert res.status == "PASS" and "MIG-005" in ids(res) and "MIG-002" not in ids(res)


def test_a_released_upgrade_script_is_still_immutable(svc):
    sql = svc / "db_upgrade_scripts/mosip_x/sql"
    sql.mkdir(parents=True, exist_ok=True)
    (sql / "1.1_to_1.2_upgrade.sql").write_text("SELECT 1;\n")
    (sql / "1.1_to_1.2_rollback.sql").write_text("SELECT 1;\n")
    _commit(svc, "mig")
    (sql / "1.1_to_1.2_upgrade.sql").write_text("SELECT 2;\n")
    assert "MIG-002" in ids(migration.run(str(svc), "HEAD"))
