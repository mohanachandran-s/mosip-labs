"""MOSIP-45850 (partner-management-services) on an ADLC Framework 0.12.0 pre-release: a 2-file bug fix could not reach COMMIT_PR.

B91: the `practice` and `http_contract` scans ran over the whole repository and every BLOCK became a transition BLOCK,
with no base comparison and no approval route. About 30 findings that already sat on the task's base commit (actuator
exposure, info logging of request bodies, test-config role keys, ...) blocked a fix that touched none of them. Now the
same scans run on the base commit too (read with `git archive`, the working tree is not touched); a finding already on
the base is WARN (a follow-up), and only what the task introduced blocks.
"""
from test_sdlc import commit_all, git  # noqa: F401

from adlc import manifest
from adlc.result import BLOCK, WARN, Result

ACT = "management.endpoints.web.exposure.include=*\n"
ROLES = ("class Ctl {\n  @PreAuthorize(\"hasAnyRole(@authorizedRoles.get{k}())\")\n  void f() {{}}\n}}\n")


def _repo(tmp_path):
    r = tmp_path / "svc"
    (r / "src/main/resources").mkdir(parents=True)
    (r / "src/main/java/x").mkdir(parents=True)
    (r / "src/main/resources/bootstrap.properties").write_text(ACT, encoding="utf-8")
    (r / "src/main/java/x/Svc.java").write_text("class Svc { int f() { return 1; } }\n", encoding="utf-8")
    git(tmp_path, "init", "-q", str(r))
    base = commit_all(r, "base")
    return r, base


def _doc(repo, base):
    return {"scope": {"repositories": [{"name": "svc", "path": str(repo), "baseline_commit": base}]}}


def _practice_findings(repo, base):
    res = Result("t")
    manifest._practice(_doc(repo, base), res)
    return [f for f in res.findings if f.rule_id == "ACT-001"]


def test_finding_already_on_base_is_a_warning_not_a_block(tmp_path):
    repo, base = _repo(tmp_path)
    (repo / "src/main/java/x/Svc.java").write_text("class Svc { int f() { return 2; } }\n", encoding="utf-8")  # the fix
    (act,) = _practice_findings(repo, base)
    assert act.severity == WARN and "already on base" in act.message


def test_finding_introduced_by_the_task_still_blocks(tmp_path):
    repo, base = _repo(tmp_path)
    (repo / "src/main/resources/application.properties").write_text(
        "management.endpoints.web.exposure.include=health,restart\n", encoding="utf-8")
    found = {f.message.split(":")[0]: f.severity for f in _practice_findings(repo, base)}
    assert found["src/main/resources/application.properties"] == BLOCK
    assert found["src/main/resources/bootstrap.properties"] == WARN


def test_without_a_known_base_every_block_still_blocks(tmp_path):
    repo, _ = _repo(tmp_path)
    res = Result("t")
    manifest._practice({"scope": {"repositories": [{"name": "svc", "path": str(repo)}]}}, res)
    assert [f.severity for f in res.findings if f.rule_id == "ACT-001"] == [BLOCK]


def test_only_new_role_keys_block():
    base = [manifest.Result("b").add("ROLE-001", BLOCK, "authorizedRoles keys with no test-config value: getA, getB")]
    branch = manifest.Result("c")
    same = branch.add("ROLE-001", BLOCK, "authorizedRoles keys with no test-config value: getA, getB")
    assert manifest._only_new([same], base, "abc")[0].severity == WARN
    grown = manifest.Result("d").add("ROLE-001", BLOCK, "authorizedRoles keys with no test-config value: getA, getB, getC")
    (out,) = manifest._only_new([grown], base, "abc")
    assert out.severity == BLOCK and out.message.endswith("getC")


def test_base_tree_is_cached_and_leaves_the_worktree_alone(tmp_path):
    repo, base = _repo(tmp_path)
    before = git(repo, "status", "--porcelain")
    first = manifest._base_tree(str(repo), base)
    assert first is not None and (first / "src/main/resources/bootstrap.properties").is_file()
    assert manifest._base_tree(str(repo), base) == first
    assert git(repo, "status", "--porcelain") == before


# --- B187: a finding in a file the task moved is matched under the file's old name -------------------------------

def _merge_into(tmp_path):
    """A service merge: the whole `old/` module moves to `merged/`, as PMS moved into admin-services."""
    r = tmp_path / "svc"
    (r / "old/src/main/resources").mkdir(parents=True)
    (r / "old/src/main/resources/bootstrap.properties").write_text(ACT + "a=1\n", encoding="utf-8")
    git(tmp_path, "init", "-q", str(r))
    base = commit_all(r, "base")
    (r / "merged/src/main/resources").mkdir(parents=True)
    git(r, "mv", "old/src/main/resources/bootstrap.properties", "merged/src/main/resources/bootstrap.properties")
    return r, base


def test_a_finding_in_a_moved_file_is_a_warning_not_a_block(tmp_path):
    repo, base = _merge_into(tmp_path)
    (act,) = _practice_findings(repo, base)
    assert act.severity == WARN
    assert "old/src/main/resources/bootstrap.properties, moved by this task" in act.message


def test_a_new_finding_in_a_moved_file_still_blocks(tmp_path):
    repo, base = _merge_into(tmp_path)
    (repo / "merged/src/main/resources/bootstrap.properties").write_text(
        "management.endpoints.web.exposure.include=health,restart\na=1\n", encoding="utf-8")   # changed exposure
    (act,) = _practice_findings(repo, base)
    assert act.severity == BLOCK


def test_the_same_finding_in_a_different_file_still_blocks(tmp_path):
    """A rename covers the moved file only: copying a finding into another file is new in that file."""
    repo, base = _merge_into(tmp_path)
    (repo / "merged/src/main/resources/application.properties").write_text(ACT, encoding="utf-8")
    found = {f.message.split(":")[0]: f.severity for f in _practice_findings(repo, base)}
    assert found["merged/src/main/resources/bootstrap.properties"] == WARN
    assert found["merged/src/main/resources/application.properties"] == BLOCK


def test_renamed_rewrites_only_a_moved_path():
    renames = {"new/A.java": "old/A.java"}
    assert manifest._renamed("new/A.java: x", renames) == "old/A.java: x"
    assert manifest._renamed("other/B.java: x", renames) == "other/B.java: x"
    assert manifest._renamed("no path here", renames) == "no path here"
