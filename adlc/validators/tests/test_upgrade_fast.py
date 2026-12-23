"""I174: a version bump does not walk the 21 states of a migration. The diff decides whether a task may stay on the fast
path (UPG-001), and whether it needs a smoke run; one batch holds the plan's approvals."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_sdlc import commit_all, doc, git

from adlc import branch_env, gitio, manifest, packets, upgrade
from adlc.__main__ import main
from adlc.result import Result

POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <artifactId>svc</artifactId><version>1.0</version>
  <properties>
    <surefire.version>3.0.0</surefire.version>
    <guava.version>31.0</guava.version>
    <maven.compiler.release>21</maven.compiler.release>
    <jackson.version>2.15.0</jackson.version>
  </properties>
  <dependencies>
    <dependency><groupId>g</groupId><artifactId>guava</artifactId><version>${guava.version}</version></dependency>
    <dependency><groupId>j</groupId><artifactId>junit</artifactId><version>5.9.0</version><scope>test</scope></dependency>
  </dependencies>
  <build><plugins>
    <plugin><artifactId>maven-surefire-plugin</artifactId><version>${surefire.version}</version></plugin>
    <plugin><artifactId>maven-shade-plugin</artifactId><version>3.2.4</version></plugin>
  </plugins></build>
</project>
"""
BUILD_BUMP = ("<surefire.version>3.0.0", "<surefire.version>3.5.0")
LIBRARY_BUMP = ("<guava.version>31.0", "<guava.version>33.0")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "svc"
    (r / "src/main/java").mkdir(parents=True)
    (r / "src/main/java/Svc.java").write_text("class Svc {}\n", encoding="utf-8")
    (r / "pom.xml").write_text(POM, encoding="utf-8")
    git(tmp_path, "init", "-q", str(r))
    return r, commit_all(r, "base")


def _bump(r, *pairs):
    text = POM
    for old, new in pairs:
        assert old in text
        text = text.replace(old, new)
    (r / "pom.xml").write_text(text, encoding="utf-8")


def _task(tmp_path, repo, monkeypatch, state="IMPLEMENTATION_PLAN", **over):
    r, base = repo
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    folder = tmp_path / "tasks" / "T1"
    (folder / "packets").mkdir(parents=True)
    (folder / "evidence").mkdir()
    (folder / "packets/IMPLEMENTATION_PLAN.md").write_text("# Plan\nguava 31 -> 33\n", encoding="utf-8")
    d = doc(task_id="T1", task_type=upgrade.TASK_TYPE, current_state=state, **over)
    d["scope"] = {"module": "svc", "approved_paths": ["pom.xml"], "base_commit": base,
                  "repositories": [{"name": "svc", "path": str(r), "role": "primary", "baseline_commit": base}]}
    d["reviews"] = {"implementation_review": "NOT_STARTED", "fresh_context_review": "NOT_STARTED"}
    m = folder / "task-manifest.json"
    m.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    manifest.stamp_manifest(str(m))
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path / "tasks"))
    return m


def _doc(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))


def _edit(m, fn):
    d = _doc(m)
    fn(d)
    Path(m).write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    manifest.stamp_manifest(str(m))


def _blocks(res):
    return {f.rule_id for f in res.findings if f.severity == "BLOCK" and not f.approved_by}


def _enforce(m, to_state):
    res = Result("t")
    packets.enforce(str(m), to_state, _doc(m), res)
    return res


def _approve(m, tmp_path, base="upstream/develop"):
    res = upgrade.approve_lines(str(m), "Mohanachandran S", base)
    assert res.status == "PASS", res.to_text()
    f = m.parent / "upgrade-approvals.txt"
    sha = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256", sha]) == 0


# --- the class of a change -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("pairs, kind", [
    ([BUILD_BUMP], "build"),
    ([("<version>5.9.0", "<version>5.11.0")], "build"),                                # a test dependency
    ([LIBRARY_BUMP], "runtime"),
    ([BUILD_BUMP, LIBRARY_BUMP], "runtime"),                                           # the riskier one decides
    ([("release>21</maven", "release>25</maven")], "runtime"),                         # the Java level
    ([("<version>3.2.4", "<version>3.6.2")], "runtime"),                               # shade builds the shipped jar
    ([("<jackson.version>2.15.0", "<jackson.version>2.18.0")], "runtime"),             # may override a parent BOM
    ([("<artifactId>maven-surefire-plugin</artifactId>",
       "<artifactId>maven-surefire-plugin</artifactId><configuration><skip>true</skip></configuration>")], "runtime"),
])
def test_the_diff_decides_the_class(tmp_path, repo, monkeypatch, pairs, kind):
    m = _task(tmp_path, repo, monkeypatch)
    _bump(repo[0], *pairs)
    assert upgrade.classify(_doc(m))["kind"] == kind


def test_a_property_another_module_uses_for_a_dependency_is_runtime(tmp_path, repo, monkeypatch):
    r, _ = repo
    (r / "child").mkdir()
    (r / "child/pom.xml").write_text("<project><dependencies><dependency><artifactId>x</artifactId>"
                                     "<version>${surefire.version}</version></dependency></dependencies></project>",
                                     encoding="utf-8")
    base = commit_all(r, "child")
    m = _task(tmp_path, (r, base), monkeypatch)
    _bump(r, BUILD_BUMP)
    assert upgrade.classify(_doc(m))["kind"] == "runtime"


def test_a_managed_test_version_is_runtime():
    managed = POM.replace("<build>", "<dependencyManagement><dependencies><dependency><artifactId>m</artifactId>"
                                     "<version>1</version><scope>test</scope></dependency></dependencies>"
                                     "</dependencyManagement><build>")
    changed = managed.replace("<version>1</version>", "<version>2</version>")
    assert upgrade.pom_reason(managed, changed, (set(), set()))


@pytest.mark.parametrize("path, kind", [
    ("pom.xml", "pom"), ("api-test/pom.xml", "pom"), (".github/workflows/push-trigger.yml", "build"),
    ("README.md", "build"), ("Dockerfile", "runtime"), ("package-lock.json", "runtime"), ("go.mod", "runtime"),
    (".mvn/wrapper/maven-wrapper.properties", "build"), (".mvn/jvm.config", "runtime"),
    ("src/main/java/A.java", "outside"), ("src/main/resources/application.properties", "outside"),
    ("svc/src/main/resources/package.json", "outside"), ("helm/svc/values.yaml", "outside"), ("**", "outside"),
])
def test_file_classes(path, kind):
    assert upgrade.file_class(path) == kind


def test_an_unreadable_change_is_never_called_safe(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch, state="IMPLEMENTATION")
    _edit(m, lambda d: (d["scope"].pop("base_commit"), d["scope"]["repositories"][0].pop("baseline_commit")))
    assert upgrade.smoke_needed(_doc(m))
    assert "UPG-002" in _blocks(_enforce(m, "DETERMINISTIC_VALIDATION"))
    assert upgrade.pom_reason("<project>", "<project/>", (set(), set()))                # does not parse


# --- staying on the path ---------------------------------------------------------------------------------------------
def test_a_source_change_leaves_the_fast_path(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch, state="IMPLEMENTATION")
    _bump(repo[0], LIBRARY_BUMP)
    assert "UPG-001" not in _blocks(_enforce(m, "DETERMINISTIC_VALIDATION"))
    (repo[0] / "src/main/java/Svc.java").write_text("class Svc { int x; }\n", encoding="utf-8")
    assert "UPG-001" in _blocks(_enforce(m, "DETERMINISTIC_VALIDATION"))
    _edit(m, lambda d: d.update(current_state="QUALITY_GATE"))
    assert "UPG-001" in _blocks(_enforce(m, "COMMIT_PR"))


def test_widen_moves_to_the_full_path_and_withdraws_the_commit_approval(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch)
    _approve(m, tmp_path)
    _edit(m, lambda d: d.update(current_state="IMPLEMENTATION"))
    assert main(["upgrade", "widen", "--id", "T1"]) != 0                                # a reason is needed
    assert main(["upgrade", "widen", "--id", "T1", "--reason", "commons API changed"]) == 0
    d = _doc(m)
    assert (d["task_type"], d["current_state"]) == ("dependency-upgrade", "IMPACT_ANALYSIS")
    live = {a["action"] for a in d["approvals"] if not a.get("consumed_by")}
    assert live == {"base_branch"}                                                      # the person's branch choice holds
    assert manifest.check(str(m)).status == "PASS"
    assert main(["upgrade", "widen", "--id", "T1", "--reason", "again"]) != 0            # it is not a fast task now


# --- one approval ----------------------------------------------------------------------------------------------------
def test_the_plan_needs_a_person_and_one_batch_covers_it(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch)
    assert "UPG-003" in _blocks(_enforce(m, "REPO_READY"))
    assert upgrade.approve_lines(str(m), "software-developer", "upstream/develop").status == "FAIL"   # an agent
    assert upgrade.approve_lines(str(m), "Mohanachandran S", "").status == "FAIL"
    assert not _doc(m)["approvals"]                                                     # writing the file records nothing
    _approve(m, tmp_path)
    assert {a["action"] for a in _doc(m)["approvals"]} == {"plan", "base_branch", "commit_pr", "push_and_pr"}
    assert not _blocks(_enforce(m, "REPO_READY"))
    assert "already approved" in upgrade.approve_lines(str(m), "Mohanachandran S", "upstream/develop").to_text()


def test_a_name_with_a_quote_or_shell_text_stays_one_word(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch)
    res = upgrade.approve_lines(str(m), "Pat O'Neil", "upstream/release-1.2.x")
    f = m.parent / "upgrade-approvals.txt"
    assert res.status == "PASS"
    assert main(["approval", "batch", "--id", "T1", "--lines", str(f), "--sha256",
                 hashlib.sha256(f.read_bytes()).hexdigest()[:12]]) == 0
    assert {a["approver"] for a in _doc(m)["approvals"]} == {"Pat O'Neil"}


def test_a_later_push_asks_only_for_commit_and_push(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch)
    _approve(m, tmp_path)
    _edit(m, lambda d: [a.update(consumed_by="x") for a in d["approvals"] if a["action"] != "plan"])
    upgrade.approve_lines(str(m), "Mohanachandran S", "upstream/develop")
    lines = (m.parent / "upgrade-approvals.txt").read_text(encoding="utf-8").splitlines()
    assert ["commit_pr" in lines[0], "push_and_pr" in lines[1], len(lines)] == [True, True, 2]


def test_a_plan_with_source_files_is_not_offered_for_approval(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch)
    _edit(m, lambda d: d["scope"].update(approved_paths=["pom.xml", "src/main/java/**"]))
    assert "UPG-001" in _blocks(upgrade.approve_lines(str(m), "Mohanachandran S", "upstream/develop"))


# --- tests matched to the risk ---------------------------------------------------------------------------------------
def test_only_a_runtime_change_needs_the_smoke_run_and_its_comparison(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch, state="SYSTEM_TEST_EXECUTION", test_plan={})
    _bump(repo[0], BUILD_BUMP)
    assert branch_env.run(str(m)).status == "PASS"
    assert "SYS-001" not in _blocks(_enforce(m, "QUALITY_GATE"))
    _bump(repo[0], LIBRARY_BUMP)
    assert "BEV-001" in _blocks(branch_env.run(str(m)))
    assert "SYS-001" in _blocks(_enforce(m, "QUALITY_GATE"))
    _edit(m, lambda d: d.update(current_state="QUALITY_GATE"))          # a build change that became a runtime one later
    assert {"SYS-001", "REG-007", "BEV-001"} <= _blocks(_enforce(m, "COMMIT_PR"))
    _bump(repo[0], BUILD_BUMP)
    assert not {"SYS-001", "REG-007", "BEV-001"} & _blocks(_enforce(m, "COMMIT_PR"))


def test_both_classes_need_the_dependency_scan(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch, state="UNIT_INTEGRATION_TEST")
    _bump(repo[0], BUILD_BUMP)
    assert "DEPSEC-001" in _blocks(_enforce(m, "IMPLEMENTATION_REVIEW"))


def _kept_run(tmp_path, repo, task="OLD", days=1, **over):
    folder = tmp_path / "tasks" / task / "evidence"
    (folder / "reports/system-tests-base").mkdir(parents=True)
    rec = {"command": "java -jar rig.jar", "tree": gitio.worktree_tree(repo[0]), "exit_code": 1, "reports": ["x.html"],
           "started_at": (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    (folder / "system-tests-base.json").write_text(json.dumps({**rec, **over}), encoding="utf-8")


def test_a_base_run_of_the_same_files_is_reused(tmp_path, repo, monkeypatch):
    m = _task(tmp_path, repo, monkeypatch)
    assert "baseline" not in upgrade.find_baseline(str(m)).inputs
    _kept_run(tmp_path, repo)
    assert upgrade.find_baseline(str(m)).inputs["baseline"].endswith("OLD/evidence/reports/system-tests-base")


@pytest.mark.parametrize("over", [{"days": 30}, {"tree": ""}, {"reports": []}, {"switched_paths": ["a"]}, {"other": True}])
def test_a_base_run_that_may_differ_is_not_reused(tmp_path, repo, monkeypatch, over):
    m = _task(tmp_path, repo, monkeypatch)
    if over.pop("other", False):
        _bump(repo[0], LIBRARY_BUMP)                                    # it tested other files than the base
    _kept_run(tmp_path, repo, **over)
    assert "baseline" not in upgrade.find_baseline(str(m)).inputs


# --- the path as a whole ---------------------------------------------------------------------------------------------
def _gate(m, *names):
    from adlc import records
    for name in names:
        assert records.stamp_gate(str(m), name, "PASS", "test").status == "PASS"


def _go(m, state):
    res = manifest.apply(str(m), state)
    assert res.status == "PASS", f"{state}: {res.to_text()}"


@pytest.mark.parametrize("pair", [BUILD_BUMP, LIBRARY_BUMP])
def test_a_task_walks_to_the_quality_gate_with_one_approval_and_one_review(tmp_path, repo, monkeypatch, pair):
    m = _task(tmp_path, repo, monkeypatch, state="S0_BOOTSTRAP_CHECK", test_plan={})
    for state in ("INTAKE", "INPUT_VALIDATION"):
        _go(m, state)
    _go(m, "IMPLEMENTATION_PLAN")                                       # no impact analysis, no design
    _approve(m, tmp_path)
    _go(m, "REPO_READY")                                                # no subtasks
    _gate(m, "repo_ready")
    _go(m, "IMPLEMENTATION")
    _bump(repo[0], pair)
    _go(m, "DETERMINISTIC_VALIDATION")
    _go(m, "UNIT_INTEGRATION_TEST")
    (m.parent / "packets/IMPLEMENTATION.md").write_text("bumped\n", encoding="utf-8")
    (m.parent / "evidence/dependency-security.json").write_text('{"command": "deps compare", "exit_code": 0}',
                                                                encoding="utf-8")
    _go(m, "IMPLEMENTATION_REVIEW")
    _edit(m, lambda d: d["reviews"].update(implementation_review="PASS"))
    assert manifest.Ctx(_doc(m)).default_next("IMPLEMENTATION_REVIEW") == "SYSTEM_TEST_EXECUTION"
    if pair is LIBRARY_BUMP:
        assert manifest.transition(str(m), "SYSTEM_TEST_EXECUTION").status == "FAIL"    # no environment yet
        _edit(m, lambda d: d.update(test_plan={"environment_kind": "local-stack",
                                               "environment": "http://127.0.0.1:8080/health"}))
    from adlc import gates
    gates.refresh(str(m), state="SYSTEM_TEST_EXECUTION")                # the command records it, for both classes
    assert manifest._gate(_doc(m), "branch_environment") == "PASS"
    _go(m, "SYSTEM_TEST_EXECUTION")
    if pair is LIBRARY_BUMP:
        assert "SYS-001" in _blocks(manifest.transition(str(m), "QUALITY_GATE"))
        (m.parent / "evidence/system-tests.json").write_text(json.dumps(
            {"command": "rig", "cwd": str(repo[0]), "exit_code": 0, "started_at": "2026-12-23T00:00:00Z",
             "commit": "c", "worktree_digest": "d", "log": "l"}), encoding="utf-8")
    _go(m, "QUALITY_GATE")
    d = _doc(m)
    assert {a["action"] for a in d["approvals"] if not a.get("consumed_by")} == {"plan", "commit_pr", "push_and_pr"}
    assert d["reviews"]["fresh_context_review"] == "NOT_STARTED"
    left = _blocks(manifest.transition(str(m), "COMMIT_PR"))
    assert ("REG-007" in left) is (pair is LIBRARY_BUMP)                # only a runtime change is compared with the base
    assert "MAN-012" in left                                            # the approved commit still waits for its gates


def test_a_red_ci_check_can_be_triaged_and_fixed():
    d = doc(task_type=upgrade.TASK_TYPE)
    ctx = manifest.Ctx(d)
    assert "FAILURE_TRIAGE" in ctx.next_states("SYSTEM_TEST_EXECUTION") + ctx.next_states("UNIT_INTEGRATION_TEST")
    assert "FAILURE_TRIAGE" in ctx.next_states("PR_CLOSEOUT")
    assert "IMPLEMENTATION" in ctx.next_states("FAILURE_TRIAGE")


def test_the_type_is_known_everywhere(tmp_path, monkeypatch):
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path))
    assert upgrade.TASK_TYPE in manifest.load_workflow()["task_types"]
    assert main(["task", "new", "--id", "U1", "--type", upgrade.TASK_TYPE]) == 0
    assert manifest.check(str(tmp_path / "U1/task-manifest.json")).status == "PASS"
    assert len(manifest.load_template(upgrade.TASK_TYPE)["path"]) < len(manifest.load_template("dependency-upgrade")["path"])
