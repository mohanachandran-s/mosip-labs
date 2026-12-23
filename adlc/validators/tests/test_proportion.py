"""I166: a design names the simplest way per mechanism, cites the precedent, and each cost of keeping behaviour the
same is the person's decision; ADLC's own files stay out of product PRs; a deferred review point keeps its direction."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from test_sdlc import doc, write

from adlc import change_scope, handover, proportion, review_round
from adlc.result import Result


def _ids(res):
    return {f.rule_id for f in res.findings if f.severity == "BLOCK" and not f.approved_by}


def _packet(tmp_path, name, text):
    d = tmp_path / "packets"
    d.mkdir(exist_ok=True)
    (d / f"{name}.md").write_text(text, encoding="utf-8")
    return d / f"{name}.md"


GOOD_DESIGN = """# Design
## Simplest option
| mechanism | simplest way | chosen | why not the simplest |
|---|---|---|---|
| skip module paths in ReqResFilter | edit the existing class | edit the existing class | |
| audiences | config only | config only | |
| module error body for unmapped paths | config only | new class | callers parse it (rig case X) |
## Kept at a cost
- per-module audience isolation on /v1/syncdata
## Settings of each service
| service | setting | standalone | merged key |
|---|---|---|---|
| hotlist | pool size | 10 | mosip.hotlist.datasource.hikari.maximum-pool-size |
"""


def test_old_tasks_are_not_held_to_it(tmp_path):
    res = Result("t")
    proportion.check_design(_packet(tmp_path, "DESIGN", "# Design\n"), doc(), res)
    assert not _ids(res)


def test_design_needs_the_simplest_way_and_the_persons_decisions(tmp_path):
    d = doc(adlc_version="1.7.0", task_type="service-consolidation")
    res = Result("t")
    proportion.check_design(_packet(tmp_path, "DESIGN", "# Design\nwe add 18 classes\n"), d, res)
    assert _ids(res) == {"PRO-001"}
    heavier = GOOD_DESIGN.replace("callers parse it (rig case X)", "")
    res = Result("t")
    proportion.check_design(_packet(tmp_path, "DESIGN", heavier), d, res)
    assert "PRO-002" in _ids(res) and "PRO-003" in _ids(res)               # no reason; isolation not decided
    d["decisions"] = [{"key": "per-module audience isolation on /v1/syncdata", "value": "drop it, one list",
                       "by": "Mohanachandran S"}]
    res = Result("t")
    proportion.check_design(_packet(tmp_path, "DESIGN", GOOD_DESIGN), d, res)
    assert not _ids(res)


def test_impact_needs_prior_art_and_a_decision_per_other_repository(tmp_path):
    d = doc(adlc_version="1.7.0")
    res = Result("t")
    proportion.check_impact(_packet(tmp_path, "IMPACT_ANALYSIS", "# Impact\n"), d, res)
    assert _ids(res) == {"PRO-001"}
    text = ("# Impact\n## Prior art\n- ff7c9bfca9: admin+masterdata audiences in mosip-config only\n"
            "## Other repositories\n- mosip-config: per-module default files\n")
    res = Result("t")
    proportion.check_impact(_packet(tmp_path, "IMPACT_ANALYSIS", text), d, res)
    assert _ids(res) == {"PRO-003"}
    res = Result("t")
    proportion.check_impact(_packet(tmp_path, "IMPACT_ANALYSIS", text.replace("- mosip-config: per-module default files",
                                                                               "- none")), d, res)
    assert not _ids(res)


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def test_adlc_files_stay_out_of_a_product_change(tmp_path):
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t"); _git(repo, "config", "user.name", "t")
    (repo / "src/A.java").write_text("class A {}\n")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "base")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / ".adlc").mkdir(); (repo / ".adlc/README.md").write_text("x\n")
    (repo / ".claude").mkdir(); (repo / ".claude/settings.json").write_text("{}\n")
    (repo / "src/A.java").write_text("class A { int x; }\n")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "change")
    d = doc(adlc_version="1.7.0")
    d["scope"]["approved_paths"] = ["src/**", ".adlc/**", ".claude/**"]
    m = write(tmp_path, d)
    res = change_scope.run(str(repo), base, m)
    assert sum(1 for f in res.findings if f.rule_id == "SCP-008" and not f.approved_by) == 2
    d["approvals"] = [{"action": "ship_adlc_files", "approver": "Mohanachandran S", "reason": "publish",
                       "scope": ".adlc/** .claude/**", "timestamp": "2026-12-23T00:00:00Z"}]
    Path(m).write_text(json.dumps(d), encoding="utf-8")
    assert not any(f.rule_id == "SCP-008" and not f.approved_by
                   for f in change_scope.run(str(repo), base, m).findings)


def test_a_deferred_point_keeps_its_direction(tmp_path):
    d = doc(task_type="review-round", current_state="IMPLEMENTATION_PLAN")
    m = write(tmp_path, d)
    review_round.add(m, "C1", "rename x", "local")
    review_round.decide(m, "C1", "agreed", "clearer", "rename x to y")
    review_round.add(m, "C5", "per-module config files", "design")
    assert review_round.decide(m, "C5", "deferred", "separate files", follow_up="").status == "FAIL"
    assert review_round.decide(m, "C5", "deferred", "separate files, pms.<key> renames",
                               follow_up="CONFIG-SPLIT").status == "PASS"
    closed = review_round.close(m, "Mohanachandran S", "done")
    assert closed.status == "PASS"                                           # deferred is decided; design not fixed here
    assert any("own task CONFIG-SPLIT" in f.message for f in closed.findings)
    rr = json.loads(Path(m).read_text(encoding="utf-8"))
    assert [c["id"] for c in rr["review_round"]["comments"] if c.get("decision") == "agreed"] == ["C1"]


def test_the_handover_lists_points_for_their_own_task(tmp_path):
    d = doc(task_type="review-round", current_state="IMPLEMENTATION_PLAN")
    d["review_round"] = {"comments": [{"id": "C5", "summary": "per-module config files", "class": "design",
                                       "status": "open", "decision": "deferred", "follow_up": "CONFIG-SPLIT",
                                       "why": "separate files"}]}
    m = write(tmp_path, d)
    text = handover.build(Path(m), json.loads(Path(m).read_text(encoding="utf-8")))
    assert "C5 -> CONFIG-SPLIT" in text and "separate files" in text
