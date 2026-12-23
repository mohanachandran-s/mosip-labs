"""I176: a fix finished for a release branch was done again from intake for develop, two hours each. `adlc task port`
carries the finished commits over in a short task, and only what differs on the target is reviewed."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from adlc import manifest, packets, port, records, task
from adlc.result import Result

CALC = '''"""Fees."""


def fee(amount):
    rate = 2
    return amount * rate


def total(amounts):
    result = 0
    for a in amounts:
        result = a
    return result


def label(amount):
    return "fee " + str(amount)
'''
FIXED = CALC.replace("result = a\n", "result += a\n")
TEST = "import sys; sys.path.insert(0, 'src')\nfrom calc import total\nassert total([1, 2]) == 3\n"
PROVE = [sys.executable, "tests/test_calc.py"]


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "core.autocrlf=false",
                           *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def put(repo, path, text):
    p = Path(repo) / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def commit(repo, subject):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-s", "-m", subject)
    return git(repo, "rev-parse", "HEAD")


def ids(res, severity="BLOCK"):
    return {f.rule_id for f in res.findings if f.severity == severity and not f.approved_by}


def load(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """Built once and copied per test: it is some thirty git processes."""
    root = tmp_path_factory.mktemp("w")
    with pytest.MonkeyPatch.context() as mp:
        _build(root, mp)
    return root


@pytest.fixture
def world(made, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDECODE", raising=False)
    root = tmp_path / "w"
    shutil.copytree(made, root)
    clone = root / "svc"
    path = clone / ".adlc-work/tasks/FIX-1/task-manifest.json"
    task._write_doc(path, json.loads(path.read_text(encoding="utf-8").replace((made / "svc").as_posix(), clone.as_posix())))
    monkeypatch.setenv("ADLC_TASKS", str(clone / ".adlc-work" / "tasks"))
    return clone


def _build(tmp_path, monkeypatch):
    """upstream/release and upstream/develop, and the finished bug-fix task FIX-1 on branch fix-release."""
    up, clone = tmp_path / "up", tmp_path / "svc"
    git(tmp_path, "init", "-q", "-b", "release", str(up))
    put(up, "src/calc.py", CALC)
    put(up, "README.md", "svc\n")
    commit(up, "start")
    git(up, "checkout", "-q", "-b", "develop")
    put(up, "src/other.py", "x = 1\n")
    commit(up, "develop moved on")
    git(tmp_path, "clone", "-q", "-c", "core.autocrlf=false", "-o", "upstream", str(up), str(clone))
    git(clone, "config", "user.name", "T")
    git(clone, "config", "user.email", "t@example.org")
    git(clone, "checkout", "-q", "-b", "fix-release", "upstream/release")
    base = git(clone, "rev-parse", "HEAD")
    put(clone, "src/calc.py", FIXED)
    put(clone, "tests/test_calc.py", TEST)
    commit(clone, "MOSIP-1 total adds the amounts")
    git(clone, "checkout", "-q", "--detach", "upstream/develop")
    (clone / ".git/info/exclude").write_text(".adlc-work/\n", encoding="utf-8")
    monkeypatch.setenv("ADLC_TASKS", str(clone / ".adlc-work" / "tasks"))
    folder = clone / ".adlc-work" / "tasks" / "FIX-1"
    (folder / "packets").mkdir(parents=True)
    (folder / "packets" / "DESIGN.md").write_text("add the amounts\n", encoding="utf-8")
    doc = task.skeleton("FIX-1", "bug-fix")
    doc.update(current_state="PR_CLOSEOUT", risk_tier="L2",
               tracker={"system": "jira", "key": "MOSIP-1", "url": "https://jira.example.org/browse/MOSIP-1",
                        "confirmed_by": "Asha"},
               approvals=[{"action": a, "approver": "Asha", "approver_type": "human", "reason": "yes", "scope": "release",
                           "timestamp": "2026-12-23T05:00:00Z"} for a in ("base_branch", "commit_pr")],
               gates=[{"gate": "unit_tests", "status": "PASS"}, {"gate": "quality_gate", "status": "PASS"}])
    doc["requirements"]["acceptance_criteria"] = [{"id": "AC-1", "text": "total is the sum", "test_ids": ["test_calc"]}]
    doc["reviews"]["implementation_review"] = "PASS"
    doc["scope"].update(module="svc", approved_paths=["src/**"], repositories=[
        {"name": "svc", "path": clone.as_posix(), "role": "primary", "branch": "fix-release", "baseline_commit": base,
         "base_ref": "upstream/release", "upstream_repo": "o/svc"}])
    doc["workspace"] = {"checkout_mode": "worktree", "clone": clone.as_posix()}
    task._write_doc(folder / "task-manifest.json", doc)


def on_develop(clone, path, text):
    """develop changes a file after the fix was cut."""
    git(clone, "checkout", "-q", "--detach", "upstream/develop")
    put(clone, path, text)
    sha = commit(clone, "develop: change")
    git(clone, "update-ref", "refs/remotes/upstream/develop", sha)


def opened(clone, state="IMPLEMENTATION"):
    """The port task with its worktree, at IMPLEMENTATION."""
    res = port.new("PORT-1", "FIX-1", "upstream/develop")
    assert res.status == "PASS", res.to_text()
    m = res.inputs["manifest"]
    assert records.approval_add(m, "base_branch", "Asha", "develop too", "svc upstream/develop").status == "PASS"
    res = task.run("worktree", "PORT-1", base="upstream/develop", branch="fix-develop")
    assert res.status == "PASS", res.to_text()
    doc = load(m)
    doc["current_state"] = state
    task._write_doc(Path(m), doc)
    return m


def moved(m, to_state):
    res = Result("t")
    packets.enforce(m, to_state, load(m), res)
    return res


def tree(m):
    return Path(load(m)["scope"]["repositories"][0]["path"])


# --- the route -------------------------------------------------------------------------------------------------------

def test_the_same_change_needs_no_second_review(world):
    before = git(world, "status", "--porcelain", "--branch")
    res = port.new("PORT-1", "FIX-1", "upstream/develop")
    assert res.status == "PASS", res.to_text()
    doc = load(res.inputs["manifest"])
    assert doc["task_type"] == "port" and doc["port"]["route"] == "same"
    assert "IMPLEMENTATION_REVIEW" not in manifest.load_template("port")["path"]
    assert doc["scope"]["approved_paths"] == ["src/calc.py", "tests/test_calc.py"]
    assert git(world, "status", "--porcelain", "--branch") == before          # nothing was checked out


def test_only_what_belongs_to_the_change_is_carried_over(world):
    doc = load(port.new("PORT-1", "FIX-1", "upstream/develop").inputs["manifest"])
    assert doc["requirements"]["acceptance_criteria"][0]["text"] == "total is the sum"
    assert doc["tracker"]["key"] == "MOSIP-1"
    assert doc["risk_tier"] == "L2"                                            # the finished task's, above the template's L1
    assert not doc["approvals"] and not doc["gates"]                           # base branch and commit are asked again
    assert doc["reviews"]["implementation_review"] == "NOT_STARTED"
    assert doc["port"]["reuse"][0].endswith("FIX-1/packets/DESIGN.md")


def test_a_changed_function_that_reads_differently_is_reviewed(world):
    # the same lines apply, but total() on develop starts somewhere else
    on_develop(world, "src/calc.py", CALC.replace("    result = 0\n", "    result = 0\n    amounts = list(amounts)\n"))
    doc = load(port.new("PORT-1", "FIX-1", "upstream/develop").inputs["manifest"])
    assert doc["port"]["route"] == "adapted" and doc["task_type"] == "port-adapted"


def test_another_function_of_the_file_does_not_matter(world):
    on_develop(world, "src/calc.py", CALC.replace("rate = 2", "rate = 3"))
    assert load(port.new("PORT-1", "FIX-1", "upstream/develop").inputs["manifest"])["port"]["route"] == "same"


def test_an_unreviewed_task_gives_no_review_to_rely_on(world):
    path = world / ".adlc-work/tasks/FIX-1/task-manifest.json"
    doc = load(path)
    doc["reviews"]["implementation_review"] = "FINDINGS"
    task._write_doc(path, doc)
    assert load(port.new("PORT-1", "FIX-1", "upstream/develop").inputs["manifest"])["task_type"] == "port-adapted"


def test_nothing_to_port_and_a_branch_that_is_not_there(world):
    on_develop(world, "src/calc.py", FIXED)
    put(world, "tests/test_calc.py", TEST)
    git(world, "update-ref", "refs/remotes/upstream/develop", commit(world, "develop: the test too"))
    assert "PRT-002" in ids(port.new("PORT-1", "FIX-1", "upstream/develop"))
    assert "TSK-002" in ids(port.new("PORT-1", "FIX-1", "upstream/nope"))
    assert "TSK-002" in ids(port.new("PORT-1", "FIX-1", "fix-release"))        # a local branch is not a target
    assert not (world / ".adlc-work/tasks/PORT-1").exists()


def test_a_port_is_not_opened_by_task_new(world):
    assert "TSK-002" in ids(task.run("new", "X", "port", repos=[str(world)]))


def test_a_release_version_in_the_change_is_reviewed(world):
    pom = "<project>\n  <version>{}</version>\n</project>\n"
    git(world, "checkout", "-q", "fix-release")
    path = world / ".adlc-work/tasks/FIX-1/task-manifest.json"
    put(world, "pom.xml", pom.format("1.8.0-SNAPSHOT"))
    doc = load(path)
    doc["scope"]["repositories"][0]["baseline_commit"] = commit(world, "release pom")
    task._write_doc(path, doc)
    put(world, "docs/install.md", "use svc 1.8.0\n")
    commit(world, "MOSIP-1 docs")
    on_develop(world, "pom.xml", pom.format("1.9.0-SNAPSHOT"))
    res = port.new("PORT-1", "FIX-1", "upstream/develop")
    assert load(res.inputs["manifest"])["task_type"] == "port-adapted" and "it writes 1.8.0" in res.to_text()
    on_develop(world, "pom.xml", pom.format("1.8.0-SNAPSHOT"))
    assert load(port.new("PORT-2", "FIX-1", "upstream/develop").inputs["manifest"])["task_type"] == "port"


# --- the worktree ----------------------------------------------------------------------------------------------------

def test_apply_leaves_the_change_uncommitted_with_its_message(world):
    m = opened(world)
    assert {"PRT-003"} <= ids(moved(m, "DETERMINISTIC_VALIDATION"))            # not applied yet
    res = port.apply(m)
    assert res.status == "PASS", res.to_text()
    assert (tree(m) / "src/calc.py").read_text(encoding="utf-8") == FIXED
    assert git(tree(m), "log", "--oneline", "upstream/develop..HEAD") == ""
    note = (Path(m).parent / "commit-message.md").read_text(encoding="utf-8")
    assert note.startswith("MOSIP-1 total adds the amounts") and "(cherry picked from commit " in note
    assert "Signed-off-by" not in note                                         # the person signs their own commit
    assert not ids(moved(m, "DETERMINISTIC_VALIDATION"))
    assert not manifest.manifest_tampered(m)


def test_apply_waits_for_implementation(world):
    assert "PRT-003" in ids(port.apply(opened(world, "REPO_READY")))


def test_an_edit_after_apply_brings_the_review_back(world):
    m = opened(world)
    port.apply(m)
    put(tree(m), "src/calc.py", FIXED.replace("result = 0", "result = 1"))
    assert "PRT-005" in ids(moved(m, "DETERMINISTIC_VALIDATION"))
    assert port.check(m).status == "PASS"
    doc = load(m)
    assert doc["task_type"] == "port-adapted" and not manifest.manifest_tampered(m)
    packet = (Path(m).parent / "packets/IMPLEMENTATION.md").read_text(encoding="utf-8")
    assert "result = 1" in packet and "- src/calc.py" in packet.split("## Resolved or edited here")[1].split("##")[0]
    assert "The same change as in FIX-1, already reviewed there: tests/test_calc.py" in packet
    put(tree(m), "src/calc.py", FIXED)
    port.check(m)
    assert load(m)["task_type"] == "port-adapted"                              # it never goes back by itself


def test_a_file_the_finished_change_does_not_have_counts(world):
    m = opened(world)
    port.apply(m)
    put(tree(m), "src/extra.py", "y = 1\n")
    assert "PRT-005" in ids(moved(m, "DETERMINISTIC_VALIDATION"))


def test_the_target_moving_on_is_not_a_difference(world):
    m = opened(world)
    port.apply(m)
    commit(tree(m), "MOSIP-1 total adds the amounts")
    on_develop(world, "src/other.py", "x = 2\n")
    git(tree(m), "rebase", "-q", "upstream/develop")
    assert not ids(moved(m, "DETERMINISTIC_VALIDATION"))


def test_a_conflict_is_resolved_and_then_reviewed(world):
    on_develop(world, "src/calc.py", CALC.replace("result = a\n", "result = max(a, result)\n"))
    m = opened(world)
    assert load(m)["port"]["route"] == "conflict" and load(m)["task_type"] == "port-adapted"
    assert "PRT-004" in ids(port.apply(m))
    assert "PRT-004" in ids(moved(m, "DETERMINISTIC_VALIDATION"))
    assert "PRT-004" in ids(port.apply(m, resolved=True))                      # the markers are still there
    put(tree(m), "src/calc.py", FIXED)
    assert "PRT-004" in ids(port.apply(m))                                     # nobody said it is resolved
    res = port.apply(m, resolved=True)
    assert res.status == "PASS", res.to_text()
    assert not ids(moved(m, "DETERMINISTIC_VALIDATION"))
    assert (tree(m) / "tests/test_calc.py").is_file()
    assert "src/calc.py" in (Path(m).parent / "packets/IMPLEMENTATION.md").read_text(encoding="utf-8")


def test_a_file_the_target_does_not_have_is_left_out(world):
    """functional-tests PR 2047 -> 2048: develop had no docs/release-process.md, and a comment still named it."""
    git(world, "checkout", "-q", "fix-release")
    path = world / ".adlc-work/tasks/FIX-1/task-manifest.json"
    put(world, "docs/release.md", "steps\n")
    doc = load(path)
    doc["scope"]["repositories"][0]["baseline_commit"] = commit(world, "release only document")
    task._write_doc(path, doc)
    put(world, "docs/release.md", "steps\nmore\n")
    put(world, "src/sonar.py", "# see docs/release.md\n")
    commit(world, "MOSIP-1 one scan")
    m = opened(world)
    assert "PRT-004" in ids(port.apply(m))
    (tree(m) / "docs/release.md").unlink()                                     # no markers in this kind of conflict
    res = port.apply(m, resolved=True)
    assert res.status == "PASS", res.to_text()
    assert not (tree(m) / "docs/release.md").exists() and (tree(m) / "src/sonar.py").is_file()
    assert "src/sonar.py names docs/release.md" in (Path(m).parent / "port-differences.md").read_text(encoding="utf-8")


def test_the_guard_lets_the_proof_run_a_suite():
    from adlc import guard
    assert guard.check_shell("python -m adlc port prove --id P -- mvn -B -Dtest=XTest test").status == "PASS"
    assert guard.check_shell("mvn -B test").status == "FAIL"


# --- the proof -------------------------------------------------------------------------------------------------------

def test_the_fix_is_proven_on_the_target(world):
    m = opened(world)
    port.apply(m)
    res = port.prove(m, PROVE)
    assert res.status in ("PASS", "WARN") and not ids(res), res.to_text()
    folder = Path(m).parent / "evidence"
    assert json.loads((folder / "reproduction.json").read_text(encoding="utf-8"))["exit_code"] != 0
    assert json.loads((folder / "port-test.json").read_text(encoding="utf-8"))["exit_code"] == 0
    assert manifest._gate(load(m), "reproduction") == "PASS"
    assert "unfixed" not in git(world, "worktree", "list")
    put(tree(m), "tests/test_calc.py", TEST + "# more\n")                      # another test than the one proven
    port.check(m)
    assert "PRT-007" in ids(moved(m, "COMMIT_PR"))


def test_a_defect_the_target_does_not_have_is_not_ported(world):
    on_develop(world, "src/calc.py", CALC.replace("    result = 0\n    for a in amounts:\n        result = a\n    return result\n",
                                                  "    return sum(amounts)\n"))
    m = opened(world)
    port.apply(m)
    put(tree(m), "src/calc.py", FIXED)
    port.apply(m, resolved=True)
    res = port.prove(m, PROVE)
    assert "PRT-007" in ids(res) and "does not fail" in res.to_text()
    assert manifest._gate(load(m), "reproduction") == "FAIL"


def test_a_refactor_has_no_failure_to_reproduce(world):
    path = world / ".adlc-work/tasks/FIX-1/task-manifest.json"
    doc = load(path)
    doc["task_type"] = "refactor"
    task._write_doc(path, doc)
    made = load(port.new("PORT-1", "FIX-1", "upstream/develop").inputs["manifest"])
    assert manifest._gate(made, "reproduction") == "NOT_APPLICABLE"


# --- a later commit on the finished task -----------------------------------------------------------------------------

def test_a_later_commit_on_the_release_is_flagged_until_ported(world):
    m = opened(world)
    port.apply(m)
    git(world, "checkout", "-q", "fix-release")
    put(world, "src/calc.py", FIXED.replace('"fee "', '"Fee "'))
    late = commit(world, "MOSIP-1 review: label")
    assert "PRT-006" in ids(moved(m, "COMMIT_PR")) and "PRT-006" in ids(moved(m, "FINAL_REPORT"))
    assert "PRT-006" in ids(port.show(m))
    assert port.apply(m).status == "PASS"
    assert late in load(m)["port"]["applied"]
    assert '"Fee "' in (tree(m) / "src/calc.py").read_text(encoding="utf-8")
    assert "PRT-006" not in ids(moved(m, "COMMIT_PR"))


def test_a_person_can_say_the_later_commit_stays_on_the_release(world):
    m = opened(world)
    port.apply(m)
    git(world, "checkout", "-q", "fix-release")
    put(world, "src/release_only.py", "z = 1\n")
    late = commit(world, "MOSIP-1 release only")
    (Path(m).parent / "approvals.yaml").write_text(
        f"approvals:\n- rule_id: PRT-006\n  target: '{late[:10]}'\n  approver: Asha\n  reason: release only\n", encoding="utf-8")
    assert "PRT-006" not in ids(moved(m, "COMMIT_PR"))


def test_an_amended_commit_is_not_a_new_one(world):
    m = opened(world)
    port.apply(m)
    git(world, "checkout", "-q", "fix-release")
    git(world, "commit", "-q", "--amend", "-m", "MOSIP-1 better words")
    assert not port.later_commits(load(m))


# --- system tests ----------------------------------------------------------------------------------------------------

def test_an_adapted_port_runs_the_system_tests_the_finished_task_ran(world):
    path = world / ".adlc-work/tasks/FIX-1/task-manifest.json"
    doc = load(path)
    doc["gates"].append({"gate": "system_tests", "status": "PASS"})
    task._write_doc(path, doc)
    m = opened(world, "QUALITY_GATE")
    d = load(m)
    assert not port.needs_system_tests(d)
    d["task_type"] = "port-adapted"
    task._write_doc(Path(m), d)
    assert "SYS-001" in ids(moved(m, "COMMIT_PR"))


# --- the whole way ---------------------------------------------------------------------------------------------------

def test_the_short_path_reaches_the_commit(world):
    """Every move as the orchestrator makes it, from INTAKE to COMMIT_PR, with the real guards."""
    res = port.new("PORT-1", "FIX-1", "upstream/develop")
    m = res.inputs["manifest"]
    walked = []

    def handoff():
        from adlc.brief import SECTIONS
        p = Path(m).parent / "packets/HANDOFF.md"
        p.parent.mkdir(exist_ok=True)
        p.write_text("\n".join(f"## {s}\n\n{load(m)['current_state']}\n" for s in SECTIONS), encoding="utf-8")

    def go(to_state):
        handoff()
        r = manifest.transition(m, to_state)
        assert not ids(r), f"{to_state}: {r.to_text()}"
        doc = load(m)
        doc["current_state"] = to_state
        task._write_doc(Path(m), doc)
        walked.append(to_state)

    def stamp(name):
        head = git(tree(m), "rev-parse", "HEAD")
        assert records.stamp_gate(m, name, "PASS", "test", head).status == "PASS"

    for s in ("INPUT_VALIDATION",):
        go(s)
    handoff()
    assert ids(manifest.transition(m, "REPO_READY")) == {"TRN-002"}              # this task asks for its own base branch
    records.approval_add(m, "base_branch", "Asha", "develop too", "svc upstream/develop")
    go("REPO_READY")
    assert task.run("worktree", "PORT-1", base="upstream/develop", branch="fix-develop").status == "PASS"
    stamp("repo_ready")
    go("IMPLEMENTATION")
    assert port.apply(m).status == "PASS"
    assert not ids(port.prove(m, PROVE))
    go("DETERMINISTIC_VALIDATION")
    stamp("build")
    go("UNIT_INTEGRATION_TEST")
    stamp("unit_tests")
    go("QUALITY_GATE")
    for g in ("secrets", "change_scope", "token_budget", "quality_gate"):
        stamp(g)
    handoff()
    assert ids(manifest.transition(m, "COMMIT_PR")) == {"TRN-002"}               # nor is commit and push carried over
    records.approval_add(m, "commit_pr", "Asha", "go", "svc fix-develop")
    go("COMMIT_PR")
    assert walked[-1] == "COMMIT_PR" and load(m)["task_type"] == "port"


def test_the_templates_are_wired_everywhere():
    for t in port.TYPES:
        assert t in manifest.load_workflow()["task_types"] and t in task.KNOWN_TYPES
        assert t in json.loads(manifest.SCHEMA.read_text(encoding="utf-8"))["properties"]["task_type"]["enum"]
    adapted = manifest.load_template("port-adapted")
    assert "IMPLEMENTATION_REVIEW" in adapted["path"] and "FRESH_CONTEXT_REVIEW" not in adapted["path"]
