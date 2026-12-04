"""B118 / DEP-003: ids in config/testCaseInterDependency.json must name an existing uniqueIdentifier, exactly."""
import json

from test_validators import edit, git, module, repo  # noqa: F401

from crewline import testcase


def _deps(repo, data, commit=False):
    p = repo / "api-test/src/main/resources/config/testCaseInterDependency.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))
    if commit:
        git(repo, "-c", "user.name=T", "-c", "user.email=t@example.org", "add", ".")
        git(repo, "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-qsm", "deps")


def ids(res):
    return {f.rule_id for f in res.findings}


def test_known_ids_pass(repo):
    _deps(repo, {"TC_demo_Get_01": ["TC_demo_Create_01"]}, commit=True)
    assert "DEP-003" not in ids(testcase.run(module(repo)))


def test_renamed_case_left_in_the_file_blocks(repo):
    _deps(repo, {"TC_demo_Get_01": ["TC_demo_Create_01"]}, commit=True)
    edit(repo, "demo/Get/Get.yml", "TC_demo_Get_01", "TC_demo_Get_02")
    res = testcase.run(module(repo), scope="changed", base="HEAD")
    f = next(f for f in res.findings if f.rule_id == "DEP-003")
    assert f.severity == "BLOCK" and "TC_demo_Get_01" in f.message


def test_a_case_only_match_is_not_a_match(repo):
    _deps(repo, {"tc_DEMO_get_01": ["TC_demo_Create_01"]}, commit=True)
    res = testcase.run(module(repo))
    f = next(f for f in res.findings if f.rule_id == "DEP-003")
    assert "differs by case" in f.message


def test_a_stale_entry_already_on_the_base_only_warns(repo):
    _deps(repo, {"TC_gone_99": ["TC_demo_Create_01"]}, commit=True)
    edit(repo, "demo/Get/Get.yml", "TC_demo_Get_01", "TC_demo_Get_02")
    res = testcase.run(module(repo), scope="changed", base="HEAD")
    f = next(f for f in res.findings if f.rule_id == "DEP-003" and "TC_gone_99" in f.message)
    assert f.severity == "WARN"
