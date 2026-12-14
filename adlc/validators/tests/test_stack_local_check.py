"""B122: STK-001 checks what a command can start, and only the stack's own config."""
from adlc import evidence, stack


def ids(res):
    return {f.rule_id for f in res.findings}


def test_compose_config_is_read_only():
    assert not stack.local_command(["docker", "compose", "-f", "x.yml", "--profile", "docker", "config", "-q"])
    assert not stack.local_command(["bash", "-c", "docker compose -p p --profile=full config -q; docker compose ps"])
    assert stack.local_command(["docker", "compose", "-p", "p", "up", "-d"])
    assert stack.local_command(["bash", "-c", "docker compose config -q && docker compose up -d"])
    assert stack.local_command(["docker-compose", "up"])
    assert stack.local_command(["mvn", "spring-boot:run"])


def test_wrapper_script_is_checked_by_what_it_runs(tmp_path):
    up = tmp_path / "start.sh"
    up.write_text("#!/bin/bash\ncd \"$1\"\ndocker compose -f deps/docker-compose.yml up -d\n", encoding="utf-8")
    assert stack.local_command(["bash", str(up), "."])
    render = tmp_path / "render.sh"
    render.write_text("#!/bin/bash\ndocker compose -f deps/docker-compose.yml --profile full config -q\n", encoding="utf-8")
    assert not stack.local_command(["bash", str(render), "."])


def test_only_the_stacks_own_config_counts(tmp_path):
    repo = tmp_path / "svc"
    (repo / "deps").mkdir(parents=True)
    (repo / "deps" / "docker-compose.yml").write_text(
        "services:\n  keymanager:\n    image: k\n  pms:\n    image: p\n", encoding="utf-8")
    (repo / "application.properties").write_text(
        "# old.url=https://dev.example.com/x\nkm.url=http://keymanager:8088/v1\n", encoding="utf-8")
    for rel in ("src/test/resources", ".adlc-work/worktrees/T-1"):
        (repo / rel).mkdir(parents=True)
        (repo / rel / "application.properties").write_text("u=https://dev.example.com/a\n", encoding="utf-8")
    assert stack.foreign_hosts(repo) == []
    (repo / "application.properties").write_text("a=https://dev.example.com/x\nb=http://unknownhost:80\n", encoding="utf-8")
    assert stack.foreign_hosts(repo) == ["application.properties: dev.example.com", "application.properties: unknownhost"]
    # inside a task worktree its own files still count
    wt = repo / ".adlc-work" / "worktrees" / "T-1"
    assert stack.foreign_hosts(wt) == ["application.properties: dev.example.com"]


def test_wrapper_that_starts_a_stack_is_refused(tmp_path):
    repo = tmp_path / "svc"
    repo.mkdir()
    (repo / "docker-compose.yml").write_text("services:\n  app:\n    environment:\n      U: https://dev.example.com/api\n",
                                             encoding="utf-8")
    script = tmp_path / "up.sh"
    script.write_text("docker compose up -d\n", encoding="utf-8")
    res = evidence.capture(str(repo), str(tmp_path / "evidence" / "stack.json"), ["bash", str(script)])
    assert res.status == "FAIL" and "STK-001" in ids(res)


def test_openapi_display_links_do_not_count_but_real_hosts_still_block(tmp_path):
    """B185: the licence and contact links shown in Swagger are not addresses the service connects to."""
    repo = tmp_path / "svc"
    repo.mkdir()
    props = repo / "application.properties"
    props.write_text("openapi.info.license.url=https://docs.mosip.io/platform/license\n"
                     "openapi.info.contact.url: https://mosip.io/contact\n"
                     "springdoc.api-docs.info.termsOfService=https://mosip.io/terms\n"
                     "openapi.info.license.name=MPL 2.0\n", encoding="utf-8")
    assert stack.foreign_hosts(repo) == []
    # an OpenAPI server URL, and any other key, still blocks
    props.write_text(props.read_text(encoding="utf-8")
                     + "openapi.service.servers[0].url=https://qa.mosip.net/v1/admin\n"
                       "mosip.kernel.auth.url=https://dev.example.com/v1/authmanager\n", encoding="utf-8")
    assert stack.foreign_hosts(repo) == ["application.properties: qa.mosip.net",
                                         "application.properties: dev.example.com"]
    res = evidence.capture(str(repo), str(tmp_path / "evidence" / "stack.json"), ["docker", "compose", "up", "-d"])
    assert res.status == "FAIL" and "STK-001" in ids(res)
