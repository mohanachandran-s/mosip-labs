"""B107: test_plan is written through crewline, never by hand (a hand edit is MAN-023 tampering).

B104: the design agents (solution-architect, api-contract-designer) have Bash, so they can submit their own packet.
"""
import json
from pathlib import Path

from test_sdlc import doc, ids, write  # noqa: F401

from crewline import branch_env, manifest, records

AGENTS = Path(__file__).resolve().parents[2] / "agents" / "architecture"


def test_set_kind_environment_and_suites(tmp_path):
    m = write(tmp_path, doc(test_plan={}))
    res = records.test_plan_set(m, "local-stack", "run-local.sh start on this machine", ["fresh-stack"], ["AC-18"])
    assert res.status == "PASS", res.to_text()
    plan = json.loads(Path(m).read_text(encoding="utf-8"))["test_plan"]
    assert plan == {"environment_kind": "local-stack", "environment": "run-local.sh start on this machine",
                    "regression_suites": ["fresh-stack"], "new_cases": ["AC-18"]}
    records.test_plan_set(m, suites=["fresh-stack", "smoke"])
    plan = json.loads(Path(m).read_text(encoding="utf-8"))["test_plan"]
    assert plan["regression_suites"] == ["fresh-stack", "smoke"] and plan["environment_kind"] == "local-stack"
    assert not manifest.manifest_tampered(m)                 # written through crewline: the checksum still holds


def test_refuses_nothing_to_set_and_an_unknown_kind(tmp_path):
    m = write(tmp_path, doc())
    assert "REC-001" in ids(records.test_plan_set(m))
    assert "REC-001" in ids(records.test_plan_set(m, "staging"))


def test_bev_remediation_names_the_command(tmp_path):
    m = write(tmp_path, doc(test_plan={}))
    res = branch_env.check(m) if hasattr(branch_env, "check") else branch_env.run(m)
    f = [x for x in res.findings if x.rule_id == "BEV-001"]
    assert f and "crewline test-plan set" in f[0].remediation


def test_design_agents_can_submit_their_packet():
    for name in ("solution-architect.md", "api-contract-designer.md"):
        head = (AGENTS / name).read_text(encoding="utf-8").split("---")[1]
        tools = [line for line in head.splitlines() if line.startswith("tools:")][0]
        assert "Bash" in tools, name
