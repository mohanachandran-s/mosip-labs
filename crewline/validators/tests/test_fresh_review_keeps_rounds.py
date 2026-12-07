"""B138: a second `crewline fresh-review` keeps the first round's packet under packets/history/."""
from __future__ import annotations

from pathlib import Path

from test_sdlc import doc, write

from crewline import packets


def test_second_round_keeps_the_first(tmp_path):
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    dest = packets.packet_path(m, "FRESH_CONTEXT_REVIEW")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("# Fresh context review\n\nF-1..F-5 and the reviewer's notes\n", encoding="utf-8")
    res = packets.build_fresh(m)
    assert res.status == "PASS"
    kept = list((dest.parent / "history").glob("FRESH_CONTEXT_REVIEW-*.md"))
    assert len(kept) == 1 and "F-1..F-5" in kept[0].read_text(encoding="utf-8")
    assert "F-1..F-5" not in dest.read_text(encoding="utf-8")          # the new reviewer's packet starts clean
    assert any("previous round is kept" in f.message for f in res.findings)


def test_unchanged_packet_is_not_copied(tmp_path):
    (tmp_path / "tasks" / "T").mkdir(parents=True)
    m = write(tmp_path / "tasks" / "T", doc())
    packets.build_fresh(m)
    packets.build_fresh(m)
    dest = packets.packet_path(m, "FRESH_CONTEXT_REVIEW")
    assert not (dest.parent / "history").exists()
