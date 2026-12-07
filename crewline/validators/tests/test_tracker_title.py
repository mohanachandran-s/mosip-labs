"""B148: `tracker link --title` records tracker.title; nothing else wrote it."""
from __future__ import annotations

import json

from pathlib import Path

from test_sdlc import doc, write

from crewline import records


def _m(tmp_path, tracker):
    return Path(write(tmp_path, doc(tracker=tracker)))


def _t(m):
    return json.loads(m.read_text(encoding="utf-8"))["tracker"]


def test_title_only_keeps_key_and_url(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = _m(tmp_path, {"key": "MOSIP-2", "url": "https://j/MOSIP-2", "title": "T3 text"})
    res = records.tracker_link(str(m), "", "", "Mohan", "Upgrade to  Spring Boot 4.1.2")
    assert res.status == "PASS"
    t = _t(m)
    assert t["key"] == "MOSIP-2" and t["url"] == "https://j/MOSIP-2" and t["title"] == "Upgrade to Spring Boot 4.1.2"


def test_new_key_drops_the_other_ticket_title(tmp_path, monkeypatch):
    monkeypatch.delenv("CREWLINE_SUBAGENT", raising=False)
    m = _m(tmp_path, {"key": "MOSIP-1", "url": "u", "title": "T3 text"})
    records.tracker_link(str(m), "MOSIP-2", "u2", "Mohan")
    assert "title" not in _t(m)


def test_agent_cannot_set_it_and_a_key_is_needed(tmp_path):
    m = _m(tmp_path, {})
    assert records.tracker_link(str(m), "", "", "Mohan", "x").status != "PASS"
    assert records.tracker_link(str(m), "MOSIP-2", "", "claude", "x").status != "PASS"
