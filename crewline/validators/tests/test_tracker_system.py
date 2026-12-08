"""B151: `task new --tracker-url` and `tracker link` set tracker.system; before, a GitHub link left MAN-017 blocking at
INTAKE (`tracker.key 1384 without tracker.system`) and no command could fix it."""
from __future__ import annotations

import json
from pathlib import Path

from test_sdlc import doc, ids, write

from crewline import manifest, records

URL = "https://github.com/mosip/admin-services/issues/1384"


def _t(m):
    return json.loads(Path(m).read_text(encoding="utf-8"))["tracker"]


def test_identity_from_urls_and_keys():
    f = manifest.tracker_identity
    assert f(URL, "1384") == ("github", "mosip/admin-services#1384")
    assert f(URL) == ("github", "mosip/admin-services#1384")
    assert f("https://github.com/mosip/x/pull/7", "#7") == ("github", "mosip/x#7")
    assert f("", "#12") == ("github", "#12")
    assert f("https://mosip.atlassian.net/browse/MOSIP-45834") == ("jira", "MOSIP-45834")
    assert f("", "MOSIP-1") == ("jira", "MOSIP-1")
    assert f("", "1384", "github") == ("github", "#1384")
    assert f("", "1384") == ("", "1384")


def test_link_repairs_the_admin_services_manifest(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc(tracker={"url": URL, "key": "1384", "linked_at": "x", "confirmed_by": ""}))
    assert "MAN-017" in ids(manifest.check(m))
    res = records.tracker_link(m, "", "", "Mohan", "Consolidate Admin-domain services into fewer pods")
    assert res.status == "PASS", res.to_text()
    t = _t(m)
    assert (t["system"], t["key"], t["url"]) == ("github", "mosip/admin-services#1384", URL)
    assert t["title"].startswith("Consolidate")
    assert not any(f.rule_id == "MAN-017" and "system" in f.message for f in manifest.check(m).findings)


def test_link_refuses_an_unknown_system(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = write(tmp_path, doc(tracker={}))
    assert "REC-001" in ids(records.tracker_link(m, "1384", "", "Mohan"))
    assert records.tracker_link(m, "1384", "", "Mohan", system="github").status == "PASS"
    assert _t(m)["key"] == "#1384"
    assert "REC-001" in ids(records.tracker_link(m, "ABC", "", "Mohan", system="jira"))


def test_task_new_tracker_url_sets_the_system(tmp_path, monkeypatch):
    from crewline import task
    monkeypatch.setenv("CREWLINE_TASKS", str(tmp_path / "tasks"))
    res = task.run("new", task_id="T-1", task_type="refactor", tracker_url=URL)
    assert res.status == "PASS", res.to_text()
    t = _t(tmp_path / "tasks" / "T-1" / "task-manifest.json")
    assert (t["system"], t["key"]) == ("github", "mosip/admin-services#1384")
