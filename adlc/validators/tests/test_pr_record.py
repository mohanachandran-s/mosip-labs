"""B217: a failing CI check moves PR_CLOSEOUT to FAILURE_TRIAGE once `adlc pr record` reads it from GitHub."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from adlc import manifest, pr_record


def _m(tmp_path):
    d = doc()
    d.update(current_state="PR_CLOSEOUT")
    return write(tmp_path, d)


VIEW = {"url": "https://github.com/mosip/admin-services/pull/1398", "title": "MOSIP-1384: consolidate",
        "headRefOid": "0677ee49d4aa", "unresolved_threads": 0,
        "statusCheckRollup": [
            {"__typename": "CheckRun", "name": "build-maven-admin-services", "status": "COMPLETED", "conclusion": "FAILURE"},
            {"__typename": "CheckRun", "name": "build-maven-apitest-masterdata", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "SKIPPED"},
            {"__typename": "StatusContext", "context": "DCO", "state": "FAILURE"}]}


def test_ci_status_from_checks():
    assert pr_record.ci_status(VIEW["statusCheckRollup"])[0] == "FAIL"
    assert pr_record.ci_status(VIEW["statusCheckRollup"])[1] == ["DCO", "build-maven-admin-services"]
    assert pr_record.ci_status([{"name": "a", "status": "IN_PROGRESS", "conclusion": ""}])[0] == "PENDING"
    assert pr_record.ci_status([{"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
                                {"context": "b", "state": "SUCCESS"}])[0] == "PASS"
    assert pr_record.parse_pr("https://github.com/mosip/admin-services/pull/1398", None) == ("mosip/admin-services", 1398)
    assert pr_record.parse_pr("1398", "mosip/admin-services") == ("mosip/admin-services", 1398)


def test_a_failing_check_opens_failure_triage(tmp_path):
    m = _m(tmp_path)
    blocked = manifest.transition(m, "FAILURE_TRIAGE")
    assert any("adlc pr record" in (f.remediation or "") for f in blocked.findings)
    res = pr_record.record(m, VIEW["url"], view=VIEW)
    assert res.status != "FAIL", [f.message for f in res.findings]
    pr = json.loads(Path(m).read_text(encoding="utf-8"))["pr"]
    assert pr["ci_status"] == "FAIL" and pr["title"].startswith("MOSIP-1384") and pr["unresolved_threads"] == 0
    assert not any(f.rule_id == "TRN-002" and "ci_status" in f.message
                   for f in manifest.transition(m, "FAILURE_TRIAGE").findings)


def test_a_bad_pr_reference_is_refused(tmp_path):
    assert pr_record.record(_m(tmp_path), "1398").status == "FAIL"            # a number needs --repo
