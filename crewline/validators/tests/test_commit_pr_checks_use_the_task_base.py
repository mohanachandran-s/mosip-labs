"""B140: COMMIT_PR checks compare with scope.base_commit; B141: FIX-001 is for code-review fixes only."""
from __future__ import annotations

from test_sdlc import doc, write

from crewline import manifest
from crewline.result import Result


def test_repo_base_reads_scope_base_commit():
    d = {"scope": {"base_commit": "8b1fd913", "repositories": [{"path": "x"}]}}
    assert manifest._repo_base(d, d["scope"]["repositories"][0]) == "8b1fd913"
    d["scope"]["repositories"][0]["baseline_commit"] = "aaaa"
    assert manifest._repo_base(d, d["scope"]["repositories"][0]) == "aaaa"     # a per-repo base still wins
    assert manifest._repo_base({"base": "bbbb"}, {}) == "bbbb"


def test_document_review_findings_need_no_fix_proof(tmp_path):
    d = doc()
    d["reviews"]["findings"] = {
        "design_readiness": [{"id": "DR-1", "status": "fixed", "severity": "MAJOR"},
                             {"id": "DR-3", "status": "open", "severity": "MINOR"}],
        "plan_readiness": [{"id": "PR-1", "status": "fixed", "severity": "MAJOR"}]}
    m = write(tmp_path, d)
    r = Result("t")
    manifest._fix_proof(m, d, r)
    assert not r.findings
    d["reviews"]["findings"]["implementation_review"] = [{"id": "R2-1", "status": "fixed", "severity": "MAJOR"}]
    r = Result("t")
    manifest._fix_proof(m, d, r)
    assert r.findings and "R2-1" in r.findings[0].message and "DR-1" not in r.findings[0].message
