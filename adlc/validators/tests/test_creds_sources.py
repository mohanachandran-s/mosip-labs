"""I135: `creds merge` fills a rig config from a value the repository commits (the local stack's compose file), or from
the person's one file for the repository, so a local run needs no hand-made values file."""
from test_sdlc import commit_all, git

from adlc import creds, guard

DEV = "local-dev-value-1"


def ids(res):
    return {f.rule_id for f in res.findings}


def _repo(tmp_path):
    r = tmp_path / "admin-services"
    (r / "deps").mkdir(parents=True)
    (r / "config").mkdir()
    git(r, "init", "-q")
    (r / "deps" / "docker-compose.yml").write_text(
        "services:\n  postgres:\n    environment:\n"
        f"      - POSTGRES_PASSWORD={DEV}\n      - POSTGRES_USER=postgres\n"
        "  other:\n    environment:\n      DB_HOST: \"postgres\"\n", encoding="utf-8")
    (r / "config" / "rig.properties").write_text("# rig\npostgres-password =\nother=1\n", encoding="utf-8")
    commit_all(r, "base")
    return r


def _text(r):
    return (r / "config" / "rig.properties").read_text(encoding="utf-8")


def test_a_committed_compose_value_fills_the_rig_under_its_new_name(tmp_path):
    r = _repo(tmp_path)
    res = creds.merge(None, [str(r / "config" / "rig.properties")], str(r / "deps" / "docker-compose.yml"),
                      ["POSTGRES_PASSWORD=postgres-password", "DB_HOST"])
    assert res.status == "PASS", res.to_text()
    assert f"postgres-password ={DEV}" in _text(r) or f"postgres-password={DEV}" in _text(r)
    assert "DB_HOST=postgres" in _text(r)                                   # quotes removed, appended
    assert DEV not in res.to_text() and DEV not in res.to_json()            # names only in the output
    res = creds.restore([str(r / "config" / "rig.properties")])
    assert res.status == "PASS" and DEV not in _text(r)


def test_an_untracked_file_is_refused_so_a_real_secret_cannot_pass_as_committed(tmp_path):
    r = _repo(tmp_path)
    (r / "secrets.env").write_text("POSTGRES_PASSWORD=real\n", encoding="utf-8")
    res = creds.merge(None, [str(r / "config" / "rig.properties")], str(r / "secrets.env"), ["POSTGRES_PASSWORD"])
    assert res.status == "FAIL" and "CRD-005" in ids(res), res.to_text()
    assert "real" not in _text(r)


def test_a_local_edit_neither_blocks_nor_is_read(tmp_path):
    r = _repo(tmp_path)
    compose = r / "deps" / "docker-compose.yml"
    compose.write_text(compose.read_text(encoding="utf-8").replace(DEV, "pasted-real") + "  # seed mount\n",
                       encoding="utf-8")                                    # the task edits the file
    res = creds.merge(None, [str(r / "config" / "rig.properties")], str(compose), ["POSTGRES_PASSWORD"])
    assert res.status == "PASS", res.to_text()
    assert DEV in _text(r) and "pasted-real" not in _text(r)               # the committed value, not the edit


def test_a_missing_key_blocks_and_names_it(tmp_path):
    r = _repo(tmp_path)
    res = creds.merge(None, [str(r / "config" / "rig.properties")], str(r / "deps" / "docker-compose.yml"),
                      ["NOPE"])
    assert res.status == "FAIL" and "CRD-006" in ids(res) and "NOPE" in res.to_text()


def test_no_source_reads_the_persons_file_for_the_repository_from_any_worktree(tmp_path, monkeypatch):
    r = _repo(tmp_path)
    home = tmp_path / "adlc-home"
    monkeypatch.setenv("ADLC_HOME", str(home))
    wt = tmp_path / "wt-feature"
    git(r, "worktree", "add", "-q", str(wt))
    target = wt / "config" / "rig.properties"
    res = creds.merge(None, [str(target)])
    assert res.status == "FAIL" and "CRD-001" in ids(res)
    assert str(home / "creds" / "admin-services.properties") in res.to_text()   # tells the person where, once
    (home / "creds").mkdir(parents=True)
    (home / "creds" / "admin-services.properties").write_text("postgres-password=cluster\n", encoding="utf-8")
    res = creds.merge(None, [str(target)])
    assert res.status == "PASS", res.to_text()
    assert "cluster" in target.read_text(encoding="utf-8") and "cluster" not in res.to_text()


def test_the_guard_lets_the_agent_run_the_tracked_merge():
    cmd = ("adlc creds merge --from-tracked admin/local-dev-setup/deps/docker-compose.yml "
           "--key POSTGRES_PASSWORD=postgres-password --into api-test/target/classes/config/masterdata.properties")
    res = guard.check_shell(cmd) if hasattr(guard, "check_shell") else None
    if res is not None:
        assert "GRD-002" not in ids(res), res.to_text()
    assert not guard._SECRET_PRINT.search(cmd)


def test_save_keeps_the_file_so_later_merges_take_no_source(tmp_path, monkeypatch):
    """I162: the person runs one --save merge; every later merge (another rig, a rebuilt target/, a later task) has no
    source and is the agent's."""
    monkeypatch.setenv("ADLC_HOME", str(tmp_path / "home"))
    r = _repo(tmp_path)
    mine = tmp_path / "mine.properties"
    mine.write_text("postgres-password=person-value-9\n", encoding="utf-8")
    rig = str(r / "config" / "rig.properties")
    res = creds.merge(None, [rig])
    assert "CRD-001" in ids(res) and "--save" in res.findings[0].remediation and rig in res.findings[0].remediation
    res = creds.merge(str(mine), [rig], save=True)
    assert res.status == "PASS" and "CRD-007" in ids(res) and "person-value-9" not in res.to_text()
    creds.restore([rig])
    res = creds.merge(None, [rig])
    assert res.status == "PASS" and "person-value-9" in _text(r)


def test_save_needs_a_from_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ADLC_HOME", str(tmp_path / "home"))
    r = _repo(tmp_path)
    res = creds.merge(None, [str(r / "config" / "rig.properties")], save=True)
    assert res.status == "FAIL" and "CRD-001" in ids(res)
