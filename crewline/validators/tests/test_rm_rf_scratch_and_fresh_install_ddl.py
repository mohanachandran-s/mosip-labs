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


def test_scratch_variable_set_in_an_earlier_part_is_expanded():
    """B115: classify_shell checks each `;`/`&&` part alone, so `S=...; rm -rf $S/base2` lost the assignment."""
    cmd = ('cd "D:/x y" && S=C:/Users/me/AppData/Local/Temp/claude/9b/scratchpad; rm -rf $S/base2; '
           "mkdir -p $S/base2\nexport JAVA_HOME=\"C:/Program Files/Java/jdk-21\"")
    assert guard.classify_shell(cmd) != "deny_rm"
    assert guard.classify_shell('S=/d/repo/src; rm -rf $S') == "deny_rm"
    assert guard.classify_shell('cd /d/repo && rm -rf $S/base2') == "deny_rm"


def test_a_script_written_by_cat_after_other_commands_is_data():
    """B116: `cd x && S=y; cat > f <<'E'` - the heredoc goes to cat, so its body is text, not commands."""
    cmd = ("cd \"D:/x y\" && S=C:/Temp/s; cat > $S/t.sh <<'E'\n#!/bin/bash\nT=\"$2\"\nrm -rf \"$T/r\"\nE\n"
           "bash $S/t.sh . $S")
    assert guard.classify_shell(cmd) != "deny_rm"
    assert guard.classify_shell("cd x && bash <<'E'\nrm -rf src\nE\n") == "deny_rm"


def test_read_only_stash_commands_are_allowed():
    """B120: a reviewer's `git stash list` was refused as if it stashed someone's work."""
    assert guard.classify_shell("git stash list") != "deny_stash"
    assert guard.classify_shell("cd x && git stash list >/dev/null; git show HEAD:a > b") != "deny_stash"
    assert guard.classify_shell("git stash show -p stash@{0}") != "deny_stash"
    for cmd in ("git stash", "git stash push -m x", "git stash pop", "git stash apply", "git stash drop",
                "git stash clear", "git stash -u", "git stash list; git stash pop"):
        assert guard.classify_shell(cmd) == "deny_stash", cmd


def test_git_checks_read_only_the_git_invocation():
    """B126: a later line's `mvn -f pom.xml clean install` is not `git clean -f`."""
    from crewline import guard
    multi = ("git diff -- run-local.sh\n"
             "crewline run --repo . --out e.json --kind build -- mvn -B -f partner/pom.xml clean install")
    assert guard.classify_shell(multi) == "other"
    assert guard.classify_shell("git log; docker compose -f a.yml push") == "other"
    assert guard.classify_shell("git status\ngit push --force") == "deny_force"
    assert guard.classify_shell("git -C x clean -xdf") == "deny_destructive"
    assert guard.classify_shell('bash -c "git reset --hard"') == "deny_destructive"
    assert guard.classify_shell("git log\ngit stash") == "deny_stash"
