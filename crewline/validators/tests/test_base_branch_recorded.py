"""B137: nothing wrote scope.repositories[].base_branch, so branch_scope was NOT_RUN on every gate refresh and the
session asked the person to hand-edit the manifest. `crewline branch --upstream <remote>/<branch>` now records it."""
from __future__ import annotations

import json

from test_sdlc import doc, write

from crewline import gates, records


def _manifest(tmp_path, **repo):
    d = doc()
    d["scope"]["repositories"] = [{"name": "pms", "path": str(tmp_path / "pms"), "role": "primary", **repo}]
    return write(tmp_path, d)


def _repo(path):
    return json.loads(open(path, encoding="utf-8").read())["scope"]["repositories"][0]


def test_upstream_records_the_base_branch(tmp_path):
    m = _manifest(tmp_path)
    res = records.record_base_branch(m, str(tmp_path / "pms"), "upstream/microservice-merge")
    assert res.status == "PASS", res.to_text()
    row = _repo(m)
    assert row["base_branch"] == "microservice-merge" and row["upstream_remote"] == "upstream"


def test_a_recorded_base_branch_is_not_replaced_by_a_check(tmp_path):
    m = _manifest(tmp_path, base_branch="develop", upstream_remote="upstream")
    res = records.record_base_branch(m, str(tmp_path / "pms"), "upstream/microservice-merge")
    assert "REC-007" in {f.rule_id for f in res.findings}
    assert _repo(m)["base_branch"] == "develop"


def test_not_run_names_the_command(tmp_path):
    class R:
        entry, path, base, manifest = {}, str(tmp_path), "abc", ""
    res = gates._branch_scope(R())
    assert res.status == "NOT_RUN" and "crewline branch --manifest" in res.summary


def test_decide_turns_a_tin009_rule_into_the_test_change_approval(tmp_path, monkeypatch):
    """B136: `rules: - rule: TIN-009` recorded an approvals.yaml entry that TIN-009 never reads."""
    import yaml
    from pathlib import Path
    from crewline import decide
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    f = tmp_path / "d.yaml"
    f.write_text(yaml.safe_dump({"by": "Mohan", "source": "chat", "rules": [
        {"rule": "TIN-009", "target": "src/test/java/x/ATest.java", "reason": "asserts the base wire format"}]}),
        encoding="utf-8")
    pre = decide.run(m, str(f))
    assert any("approval test_change on src/test/java/x/ATest.java" in x.message for x in pre.findings)
    done = decide.run(m, str(f), apply=True)
    assert done.status == "PASS", done.to_text()
    d = json.loads(Path(m).read_text(encoding="utf-8"))
    assert any(a.get("action") == "test_change" and "ATest.java" in str(a.get("scope")) for a in d["approvals"])
    assert not (Path(m).parent / "approvals.yaml").exists()
