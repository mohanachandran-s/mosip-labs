"""I175: a Java upgrade must not leave a library or a ref-impl on the old Java. The smoke run cannot show it."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from test_sdlc import commit_all, doc, git

from adlc import javalevel, manifest, packets
from adlc.__main__ import main
from adlc.result import Result

POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <groupId>io.mosip.svc</groupId><artifactId>svc</artifactId><version>1.0</version>
  <properties><maven.compiler.release>21</maven.compiler.release></properties>
</project>
"""
DOCKER = ("FROM eclipse-temurin:21-jre-alpine\nARG loader_path=/home/mosip/additional_jars/\n"
          "ENV loader_path_env=${loader_path}\nCOPY ./target/svc-*.jar svc.jar\n"
          "CMD wget -q --show-progress \"${iam_adapter_url_env}\" -O \"${loader_path_env}\"/kernel-auth-adapter.jar; \\\n"
          "    java -Dloader.path=\"${loader_path_env}\" -jar svc.jar\n")
DECLARED = 'java:\n  runtime_jars:\n    - {name: kernel-auth-adapter, artifact: "io.mosip.kernel:kernel-auth-adapter:1.3.0"}\n'


def cls(java):
    return b"\xca\xfe\xba\xbe\x00\x00" + (java + 44).to_bytes(2, "big") + b"rest"


def jar(java, extra=None, nested=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a/A.class", cls(java))
        z.writestr("META-INF/versions/99/a/A.class", cls(99))
        z.writestr("module-info.class", cls(98))
        for name, body in {**(extra or {}), **{f"BOOT-INF/lib/{n}": b for n, b in (nested or {}).items()}}.items():
            z.writestr(name, body)
    return buf.getvalue()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A service repository, a fake local Maven repository, and a task."""
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    monkeypatch.delenv("ADLC_PACK", raising=False)
    r = tmp_path / "clones" / "svc"
    r.mkdir(parents=True)
    (r / "pom.xml").write_text(POM, encoding="utf-8")
    (r / "Dockerfile").write_text(DOCKER, encoding="utf-8")
    (r / ".gitignore").write_text("target/\n", encoding="utf-8")
    (r / ".adlc").mkdir()
    (r / ".adlc/module.yaml").write_text(DECLARED, encoding="utf-8")
    git(tmp_path, "init", "-q", str(r))
    base = commit_all(r, "base")

    class World:
        repo, m2, rows = r, tmp_path / "m2", []
        manifest = tmp_path / "tasks/T1/task-manifest.json"

        def dep(self, group, artifact, java, body=None, origin="central", listed=True, version="1.3.0"):
            d = self.m2.joinpath(*group.split("."), artifact, version)
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{artifact}-{version}.jar"
            f.write_bytes(jar(java) if body is None else body)
            (d / "_remote.repositories").write_text(f"#note\n{f.name}>{origin}=\n", encoding="utf-8")
            if listed:
                self.rows.append((group, artifact, version, str(f)))
            return f

        def package(self, java, **kw):
            (r / "target").mkdir(exist_ok=True)
            (r / "target/svc-1.0.jar").write_bytes(jar(java, **kw))
            (r / "target/svc-1.0-sources.jar").write_bytes(b"not read")

        def upgrade(self, java=25):
            (r / "pom.xml").write_text(POM.replace("21", str(java)), encoding="utf-8")
            (r / "Dockerfile").write_text(DOCKER.replace("temurin:21", f"temurin:{java}"), encoding="utf-8")

        def run(self, *args):
            return main(["upgrade", "deps", "--id", "T1", "--target", "25", *args])

        def rules(self, src, to, severity="BLOCK"):
            d = json.loads(self.manifest.read_text(encoding="utf-8"))
            d["current_state"] = src
            res = Result("t")
            packets.enforce(str(self.manifest), to, d, res)
            return {f.rule_id for f in res.findings if f.severity == severity and f.rule_id.startswith(("JLV", "HD"))}

        def commit(self):
            return self.rules("QUALITY_GATE", "COMMIT_PR")

        def edit(self, fn):
            d = json.loads(self.manifest.read_text(encoding="utf-8"))
            fn(d)
            self.manifest.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
            manifest.stamp_manifest(str(self.manifest))

        def record(self, name, java, kind):
            (self.manifest.parent / "evidence" / name).write_text(json.dumps(
                {"command": "mvn verify", "exit_code": 0, "kind": kind, "java_version": java, "cwd": str(r),
                 "started_at": "2026-12-23T00:00:00Z"}), encoding="utf-8")

    w = World()
    w.rows = []
    (w.manifest.parent / "evidence").mkdir(parents=True)
    d = doc(task_id="T1", task_type="dependency-upgrade-fast", adlc_version="1.7.0", current_state="IMPLEMENTATION_PLAN")
    d["scope"] = {"module": "svc", "approved_paths": ["pom.xml", "Dockerfile"], "base_commit": base,
                  "repositories": [{"name": "svc", "path": str(r), "role": "primary", "baseline_commit": base,
                                    "base_branch": "main"}]}
    w.manifest.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    manifest.stamp_manifest(str(w.manifest))
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path / "tasks"))
    monkeypatch.setattr(javalevel, "_m2", lambda: w.m2)
    monkeypatch.setattr(javalevel, "maven_jars", lambda root, module: (list(w.rows), ""))
    w.dep("io.mosip.kernel", "kernel-auth-adapter", 25, listed=False)
    return w


# --- reading ---------------------------------------------------------------------------------------------------------
def test_a_multi_release_jar_is_its_base_level():
    assert javalevel.read_jar(jar(21))["level"] == 21


@pytest.mark.parametrize("ref, java", [
    ("eclipse-temurin:21-jre-alpine", 21), ("mosipid/openjdk-21-jre:21.0.4", 21), ("openjdk:8-jdk-alpine", 8),
    ("eclipse-temurin:25.0.1_8-jre-alpine", 25), ("openjdk:1.8", 8), ("mosipid/openjdk-21-jre", 21),
    ("reg.example.org:5000/openjdk:25", 25), ("maven:3.9-eclipse-temurin-21", 21), ("nginx:1.29", None), ("base:stable", None),
])
def test_image_levels(ref, java):
    assert javalevel.image_level(ref) == java


def test_the_last_stage_decides_the_image():
    text = "ARG V=25\nFROM maven:3.9-eclipse-temurin-21 AS build\nFROM eclipse-temurin:${V}-jre AS base\nFROM base\n"
    assert javalevel.final_image(text) == "eclipse-temurin:25-jre"


def test_downloads_are_found_in_a_start_command():
    assert javalevel.runtime_downloads(DOCKER) == ({"kernel-auth-adapter.jar"}, [], True)
    assert javalevel.runtime_downloads("curl -L https://x/y/icu4j.jar -o lib/ref.jar\n")[0] == {"ref.jar"}
    assert javalevel.runtime_downloads("# wget a.jar\nCOPY ./target/a.jar a.jar\n") == (set(), [], False)
    assert javalevel.runtime_downloads('ADD ./lib/* "${loader_path_env}"/\n')[1] == ["./lib/*"]


def test_the_maven_listing_is_parsed():
    text = ("\nThe following files have been resolved:\n"
            "   io.mosip.kernel:kernel-core:jar:1.3.1-rc.1:compile:C:\\m2\\kernel-core-1.3.1-rc.1.jar -- module kernel.core (auto)\n"
            "   g:a:jar:lite:2.0:runtime:/m2/a-2.0-lite.jar -- module a \x1b[0;1m[auto]\x1b[m\n"
            "   g:o:jar:3.0:compile (optional):/m2/o-3.0.jar\n   g:p:pom:1:compile:/m2/p-1.pom\n   none\n")
    assert javalevel.parse_list(text) == [
        ("io.mosip.kernel", "kernel-core", "1.3.1-rc.1", "C:\\m2\\kernel-core-1.3.1-rc.1.jar"),
        ("g", "a", "2.0", "/m2/a-2.0-lite.jar"), ("g", "o", "3.0", "/m2/o-3.0.jar")]


# --- rules -----------------------------------------------------------------------------------------------------------
def test_a_clean_upgrade_passes(world):
    world.dep("io.mosip.kernel", "kernel-core", 25)
    world.dep("org.apache", "commons", 8)                          # third-party and older: normal
    world.upgrade()
    world.package(25)
    assert world.run() == 0
    assert world.commit() == set()
    assert "JLV-004" in world.rules("QUALITY_GATE", "COMMIT_PR", "INFO")


@pytest.mark.parametrize("task_type", javalevel.UPGRADES)
def test_an_own_jar_left_behind_warns_in_the_plan_and_blocks_the_commit(world, task_type):
    world.edit(lambda d: d.update(task_type=task_type))
    world.dep("io.mosip.kernel", "kernel-core", 21)
    world.upgrade()
    world.package(25)
    assert world.run() == 0
    assert "JLV-003" not in world.rules("IMPLEMENTATION_PLAN", "REPO_READY")
    assert "JLV-003" in world.rules("IMPLEMENTATION_PLAN", "REPO_READY", "WARN")
    assert world.commit() == {"JLV-003"}


def test_the_ref_impl_downloaded_at_start_is_checked(world):
    world.dep("io.mosip.kernel", "kernel-auth-adapter", 21, listed=False)
    world.upgrade()
    world.package(25)
    world.run()
    assert world.commit() == {"JLV-003"}


def test_only_a_person_with_a_ticket_accepts_an_own_jar(world):
    world.dep("io.mosip.kernel", "kernel-core", 21)
    world.upgrade()
    world.package(25)
    world.run()
    lim = {"id": "JLV-1", "refs": ["kernel-core", "other"], "text": "next sprint", "accepted_by": "Mohan"}
    world.edit(lambda d: d.update(known_limitations=[lim]))
    assert world.commit() == {"JLV-003"}                           # no ticket
    world.edit(lambda d: d.update(known_limitations=[{**lim, "follow_up": "MOSIP-1", "accepted_by": "software-developer"}]))
    assert world.commit() == {"JLV-003"}                           # an agent
    world.edit(lambda d: d.update(known_limitations=[{**lim, "follow_up": "MOSIP-1", "refs": ["other"]}]))
    assert world.commit() == {"JLV-003"}                           # another jar
    world.edit(lambda d: d.update(known_limitations=[{**lim, "follow_up": "MOSIP-1"}]))
    assert world.commit() == set()


def test_a_jar_newer_than_the_image_blocks(world):
    world.dep("org.example", "newer", 25)
    world.upgrade()
    (world.repo / "Dockerfile").write_text(DOCKER, encoding="utf-8")   # the image was forgotten
    world.package(25)
    world.run()
    assert world.commit() == {"JLV-002", "JLV-007"}


def test_an_undeclared_runtime_jar_blocks_the_plan(world):
    (world.repo / ".adlc/module.yaml").write_text("module: svc\n", encoding="utf-8")
    assert world.run() != 0
    assert "JLV-006" in world.rules("IMPLEMENTATION_PLAN", "REPO_READY")


@pytest.mark.parametrize("break_it", ["missing", "corrupt"])
def test_an_unread_jar_is_not_run_never_a_pass(world, capsys, break_it):
    f = world.dep("io.mosip.kernel", "kernel-auth-adapter", 25, listed=False)
    f.unlink() if break_it == "missing" else f.write_bytes(b"not a zip")
    assert world.run() != 0
    assert "NOT_RUN" in capsys.readouterr().out
    assert "JLV-005" in world.rules("IMPLEMENTATION_PLAN", "REPO_READY")


def test_a_failed_maven_listing_is_not_run(world, monkeypatch, capsys):
    monkeypatch.setattr(javalevel, "maven_jars", lambda root, module: ([], "mvn failed"))
    assert world.run() != 0
    assert "NOT_RUN" in capsys.readouterr().out


def test_a_version_only_installed_here_is_not_published(world):
    world.dep("io.mosip.kernel", "kernel-core", 25, origin="")
    world.upgrade()
    world.package(25)
    world.run()
    assert world.commit() == {"JLV-009"}


def test_the_packaged_jar_is_read_with_what_it_bundles(world):
    own = jar(21, extra={"META-INF/maven/io.mosip.x/ref-impl/pom.properties": "a=b"})
    world.upgrade()
    world.package(25, nested={"ref-impl-1.jar": own})
    world.run()
    assert world.commit() == {"JLV-003"}
    world.package(21)                                              # built with the old level
    world.run()
    assert world.commit() == {"JLV-003"}


def test_the_plan_inventory_does_not_serve_the_commit(world):
    world.run()                                                    # before the edit, nothing packaged
    world.upgrade()
    assert "JLV-001" not in world.rules("IMPLEMENTATION", "DETERMINISTIC_VALIDATION")
    assert "JLV-001" in world.commit()


def test_a_java_change_without_an_inventory_or_outside_it_blocks(world):
    world.upgrade()
    assert "JLV-001" in world.rules("IMPLEMENTATION", "DETERMINISTIC_VALIDATION")
    (world.repo / "other").mkdir()
    (world.repo / "other/pom.xml").write_text(POM, encoding="utf-8")
    world.run("--module", "other")
    assert "JLV-001" in world.rules("IMPLEMENTATION", "DETERMINISTIC_VALIDATION")
    world.run()
    world.upgrade(26)                                              # not the recorded target
    assert "JLV-001" in world.rules("IMPLEMENTATION", "DETERMINISTIC_VALIDATION")


def test_an_upgrade_that_keeps_its_java_needs_none_of_this(world):
    (world.repo / "pom.xml").write_text(POM.replace("<version>1.0", "<version>1.1"), encoding="utf-8")
    assert world.commit() == set()


def test_a_task_from_before_1_7_0_is_not_affected(world):
    world.edit(lambda d: d.update(adlc_version="1.6.2"))
    world.upgrade()
    assert world.commit() == set()


@pytest.mark.parametrize("said, wrong", [('openjdk version "21.0.9"', True), ('openjdk version "25.0.1" 2025', False), ("", True)])
def test_records_must_come_from_the_target_jdk(world, said, wrong):
    world.upgrade()
    world.package(25)
    world.run()
    world.record("build-base.json", 'java version "21.0.9"', "build")   # the baseline may use the old one
    world.record("build.json", said, "build")
    assert ("JLV-008" in world.rules("UNIT_INTEGRATION_TEST", "IMPLEMENTATION_REVIEW")) is wrong
    assert ("JLV-008" in world.commit()) is wrong


@pytest.mark.parametrize("task_type", javalevel.UPGRADES)
def test_hard_dependencies_are_checked_for_upgrades(world, task_type):
    git(world.repo, "branch", "-M", "main")
    sha = git(world.repo, "rev-parse", "HEAD").strip()
    world.edit(lambda d: d.update(task_type=task_type, hard_dependencies=[{"repo": "svc", "sha": sha}]))
    assert world.rules("REPO_READY", "IMPLEMENTATION") == set()
    git(world.repo, "checkout", "-q", "-b", "side")
    (world.repo / "x.md").write_text("x\n", encoding="utf-8")
    side = commit_all(world.repo, "not merged")
    world.edit(lambda d: d.update(hard_dependencies=[{"repo": "svc", "sha": side}]))
    assert "HD-002" in world.rules("REPO_READY", "IMPLEMENTATION")
    assert "HD-002" in world.commit()


def test_neighbouring_consumers_on_the_old_java_are_listed(world, tmp_path):
    other = tmp_path / "clones" / "consumer"
    other.mkdir()
    (other / "pom.xml").write_text(POM.replace(">svc<", ">consumer<").replace("</project>", (
        "<dependencies><dependency><groupId>io.mosip.svc</groupId><artifactId>svc</artifactId></dependency></dependencies>"
        "</project>")), encoding="utf-8")
    git(tmp_path, "init", "-q", str(other))
    commit_all(other, "c")
    world.run()
    assert "JLV-010" in world.rules("IMPLEMENTATION_PLAN", "REPO_READY", "WARN")


def test_the_approval_shows_the_gaps_and_waits_for_unread_jars(world):
    from adlc import upgrade
    (world.manifest.parent / "packets").mkdir()
    (world.manifest.parent / "packets/IMPLEMENTATION_PLAN.md").write_text("# Plan\n", encoding="utf-8")
    f = world.dep("io.mosip.kernel", "kernel-core", 21)
    world.run()
    res = upgrade.approve_lines(str(world.manifest), "Mohanachandran S", "upstream/develop")
    assert res.status == "PASS" and "JLV-003" in res.to_text()
    f.unlink()
    world.run()
    assert upgrade.approve_lines(str(world.manifest), "Mohanachandran S", "upstream/develop").status == "FAIL"
