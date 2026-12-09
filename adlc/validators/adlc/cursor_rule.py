"""The ADLC Framework rule for Cursor, rendered for a module that runs ADLC Framework through .cursor/adlc.py.

  python .cursor/adlc.py rule        (calls `adlc cursor-rule`)

The module commits only a short, stable rule (templates/module-cursor/adlc.mdc) that tells the agent to run this; the
workflow itself comes from the cached ADLC Framework core, so it changes when ADLC Framework is updated, not when the module is.
"""
from __future__ import annotations

from pathlib import Path

CORE = Path(__file__).resolve().parents[2]


def render(core: Path = CORE) -> str:
    text = (core / "adapters" / "cursor" / "adlc.mdc").read_text(encoding="utf-8")
    if text.startswith("---"):
        text = text.split("---", 2)[2].lstrip("\n")
    text = text.replace("{{CORE}}", core.as_posix())
    text = text.replace("python -m adlc", "python .cursor/adlc.py")
    text = text.replace("(from `" + core.as_posix() + "/validators`)", "")
    text = text.replace("Fail-closed hooks (`.cursor/hooks.json`) call `python .cursor/adlc.py guard`",
                        "Fail-closed hooks (`.cursor/hooks.json`, through `.cursor/adlc.py`) run the ADLC Framework guard")
    try:
        import json
        version = json.loads((core / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version", "")
    except (OSError, ValueError):
        version = ""
    head = (f"# ADLC Framework {version} for this repository (Cursor)\n\n"
            f"ADLC Framework core (cached, read-only): `{core.as_posix()}`. Task records: `<clone>/.adlc-work/tasks/<id>/`, "
            "worktrees `<clone>/.adlc-work/worktrees/<id>` (both excluded from git).\n\n")
    return head + text


def run() -> int:
    print(render())
    return 0
