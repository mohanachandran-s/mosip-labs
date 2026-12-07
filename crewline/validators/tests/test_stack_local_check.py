"""B122: STK-001 checks what a command can start, and only the stack's own config."""
from crewline import evidence, stack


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
    for rel in ("src/test/resources", ".crewline-work/worktrees/T-1"):
        (repo / rel).mkdir(parents=True)
        (repo / rel / "application.properties").write_text("u=https://dev.example.com/a\n", encoding="utf-8")
    assert stack.foreign_hosts(repo) == []
    (repo / "application.properties").write_text("a=https://dev.example.com/x\nb=http://unknownhost:80\n", encoding="utf-8")
    assert stack.foreign_hosts(repo) == ["application.properties: dev.example.com", "application.properties: unknownhost"]
    # inside a task worktree its own files still count
    wt = repo / ".crewline-work" / "worktrees" / "T-1"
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
