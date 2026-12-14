"""I117: `adlc ac link` traces an acceptance criterion to its tests and code without hand-editing the manifest."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, write

from adlc import manifest, records, traceability


def _m(tmp_path):
    d = doc()
    d.setdefault("requirements", {})["acceptance_criteria"] = [{"id": "AC-1", "text": "WHEN x THE SYSTEM SHALL y"}]
    return write(tmp_path, d)


def _ac(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))["requirements"]["acceptance_criteria"][0]


def test_link_writes_each_kind_once_and_keeps_the_checksum_valid(tmp_path):
    m = _m(tmp_path)
    assert records.ac_link(m, "AC-1", ["PartnerServiceTest#rejectsUnknown"]).status == "PASS"
    assert records.ac_link(m, "AC-1", ["PartnerApiTest#returns401"], "component", ["admin/X.java:12"]).status == "PASS"
    assert records.ac_link(m, "AC-1", ["partnerservicetest#rejectsunknown"]).status == "PASS"      # already there
    ac = _ac(m)
    assert ac["test_ids"] == ["PartnerServiceTest#rejectsUnknown"]
    assert ac["component_test_ids"] == ["PartnerApiTest#returns401"] and ac["code_refs"] == ["admin/X.java:12"]
    assert not manifest.manifest_tampered(m)


def test_a_link_alone_does_not_pass_traceability(tmp_path):
    m = _m(tmp_path)
    records.ac_link(m, "AC-1", ["PartnerServiceTest#rejectsUnknown"])
    ids = {f.rule_id for f in traceability.run(m).findings if f.severity == "BLOCK"}
    assert "TRC-001" not in ids and "TRC-003" in ids                     # no recorded result for the linked test


def test_link_refuses_an_unknown_criterion_or_nothing_to_link(tmp_path):
    m = _m(tmp_path)
    assert records.ac_link(m, "AC-9", ["T#t"]).status == "FAIL"
    assert records.ac_link(m, "AC-1", []).status == "FAIL"
    assert records.ac_link(m, "AC-1", ["T#t"], "e2e").status == "FAIL"


def test_trc_001_names_the_command(tmp_path):
    m = _m(tmp_path)
    (f,) = [f for f in traceability.run(m).findings if f.rule_id == "TRC-001"]
    assert "adlc ac link --ac AC-1" in f.remediation
