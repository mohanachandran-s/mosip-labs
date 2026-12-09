"""I90: USE-007 on FACTS.md says to condense it; other packets keep the packet advice. Both still block."""
from __future__ import annotations

from crewline import usage
from crewline.result import Result


def test_facts_md_is_told_to_condense(tmp_path):
    packets = tmp_path / "packets"
    packets.mkdir()
    (packets / "FACTS.md").write_text("f" * 41, encoding="utf-8")
    (packets / "DESIGN.md").write_text("d" * 41, encoding="utf-8")
    res = Result("usage")
    usage._check_packets(str(tmp_path / "task-manifest.json"), {"packet_max_chars": 40}, res)
    by = {f.path: f for f in res.findings if f.rule_id == "USE-007"}
    assert by["FACTS.md"].severity == "BLOCK" and "condense it" in by["FACTS.md"].message
    assert by["DESIGN.md"].severity == "BLOCK" and "not the repo" in by["DESIGN.md"].message
