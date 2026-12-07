"""B146: right after /compact the newest usage line is the pre-compact one; the compact boundary resets it."""
from __future__ import annotations

import json

from crewline import usage


def _line(**kw):
    return json.dumps(kw) + "\n"


def test_compact_boundary_after_the_last_usage_resets_context(tmp_path):
    t = tmp_path / "s.jsonl"
    big = {"input_tokens": 2, "cache_creation_input_tokens": 480, "cache_read_input_tokens": 152000}
    t.write_text(_line(type="assistant", message={"usage": big})
                 + _line(type="system", subtype="compact_boundary", content="Conversation compacted"), encoding="utf-8")
    doc = {"usage_transcripts": [str(t)]}
    assert usage.current_context("m.json", doc)[0] == 0
    small = {"input_tokens": 1, "cache_creation_input_tokens": 300, "cache_read_input_tokens": 64000}
    with t.open("a", encoding="utf-8") as fh:
        fh.write(_line(type="assistant", message={"usage": small}))
    assert usage.current_context("m.json", doc)[0] == 64301


def test_a_message_quoting_compact_boundary_is_not_one(tmp_path):
    t = tmp_path / "s.jsonl"
    big = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 160000}
    t.write_text(_line(type="assistant", message={"usage": big})
                 + _line(type="user", message={"content": "grep compact_boundary \"compact_boundary\""}), encoding="utf-8")
    assert usage.current_context("m.json", {"usage_transcripts": [str(t)]})[0] == 160000
