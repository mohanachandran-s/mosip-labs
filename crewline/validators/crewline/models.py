"""Which model tier an agent should run on. Packs override core/models.yaml by shipping the same keys."""
from __future__ import annotations

from pathlib import Path

import yaml

CORE = Path(__file__).resolve().parents[2] / "core" / "models.yaml"


def load(path: Path = CORE) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def tier(agent: str, risk: str = "", spec: dict | None = None) -> str:
    spec = load() if spec is None else spec
    tiers = spec.get("tiers") or {}
    chosen = (spec.get("agents") or {}).get(agent) or spec.get("default") or "mid"
    escalated = (spec.get("risk") or {}).get(risk)
    if escalated:
        chosen = escalated
    return str(tiers.get(chosen, chosen))


def for_state(state: str, risk: str = "", spec: dict | None = None) -> str:
    spec = load() if spec is None else spec
    agent = (spec.get("states") or {}).get(state) or "orchestrator"
    return tier(agent, risk, spec)
