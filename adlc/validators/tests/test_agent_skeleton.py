"""Agents on `skeleton: 2` (docs/agent-skeleton.md) keep the sections that make them executable, in order."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

AGENTS = Path(__file__).resolve().parents[2] / "agents"
SECTIONS = ["Inputs", "Entry checks", "Produces", "Procedure", "When something fails", "Stop and ask the user",
            "Done when", "Example", "Must not", "Output contract"]


def _skeleton2() -> list[Path]:
    return [p for p in sorted(AGENTS.rglob("*.md")) if re.search(r"^skeleton:\s*2\s*$", p.read_text(encoding="utf-8"), re.M)]


def test_model_tier_escalates_with_risk():
    from adlc.models import for_state, tier
    assert tier("security-engineer") == "top"
    assert tier("software-developer", "L2") == "top"                         # 1.6.0: every state defaults to top
    cheaper = {"tiers": {"top": "top", "mid": "mid"}, "default": "mid", "risk": {"L4": "top"}}
    assert tier("failure-analyst", "L2", cheaper) == "mid"
    assert tier("failure-analyst", "L4", cheaper) == "top"
    assert for_state("IMPLEMENTATION_REVIEW") == "top"


def test_every_agent_declares_skeleton_2():
    missing = {p.stem for p in AGENTS.rglob("*.md")} - {p.stem for p in _skeleton2()}
    assert not missing, f"agents not on skeleton 2: {sorted(missing)}"


@pytest.mark.parametrize("path", _skeleton2(), ids=lambda p: p.stem)
def test_sections_present_in_order(path):
    text = path.read_text(encoding="utf-8")
    heads = [re.sub(r"\s*\(.*$", "", h).strip() for h in re.findall(r"^## (.+)$", text, re.M)]
    found = [h for h in heads if h in SECTIONS]
    assert found == SECTIONS, f"{path.name}: sections {found}"


@pytest.mark.parametrize("path", _skeleton2(), ids=lambda p: p.stem)
def test_tables_and_commands_are_concrete(path):
    text = path.read_text(encoding="utf-8")

    def body(name: str) -> str:
        m = re.search(rf"^## {re.escape(name)}.*?$(.*?)(?=^## )", text, re.M | re.S)
        return m.group(1) if m else ""

    assert "| Check | How |" in body("Entry checks"), "entry checks must be a Check | How table"
    assert "| What you see | Do |" in body("When something fails"), "failures must be a What you see | Do table"
    assert body("When something fails").count("\n|") >= 5, "at least three failure rows"
    assert "adlc " in body("Done when"), "done must be a adlc command or record, not an opinion"
    assert re.search(r"`adlc [a-z-]+", body("Procedure")), "the procedure names the commands it runs"
