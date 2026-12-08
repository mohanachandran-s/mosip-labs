"""B155: `packet submit` refuses a packet over packet_max_chars, while its author can still trim it."""
from __future__ import annotations

from pathlib import Path

from test_sdlc import doc, ids, write

from crewline import records


def test_oversized_packet_is_refused_at_submit(tmp_path):
    m = write(tmp_path, doc())
    pk = Path(tmp_path) / "packets"
    pk.mkdir()
    (pk / "IMPACT_ANALYSIS.md").write_text("x" * 35842, encoding="utf-8")
    res = records.packet_submit(m, "IMPACT_ANALYSIS", "impact-analyst", "ctx")
    assert "USE-007" in ids(res) and "FACTS.md" in res.findings[0].remediation
    (pk / "IMPACT_ANALYSIS.md").write_text("x" * 15000, encoding="utf-8")
    (pk / "FACTS.md").write_text("y" * 30000, encoding="utf-8")          # facts live outside the packet cap
    assert records.packet_submit(m, "IMPACT_ANALYSIS", "impact-analyst", "ctx").status == "PASS"
    (pk / "IMPACT_ANALYSIS-annex.md").write_text("z" * 6000, encoding="utf-8")
    assert "USE-007" in ids(records.packet_submit(m, "IMPACT_ANALYSIS", "impact-analyst", "ctx"))
