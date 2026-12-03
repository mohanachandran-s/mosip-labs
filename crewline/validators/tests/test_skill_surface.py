"""skill-surface: harness load, rule-id overlap, instruction scan, skill lift (issue 177)."""
import json
from pathlib import Path

from crewline.skill_surface import run

ROOT = Path(__file__).resolve().parents[2]
RULES = "APR-002, APR-003, MAN-010, GRD-002, GRD-006, TIN-009, ASB-001, ASB-002, USE-014, USE-015"


def ids(res):
    return [f.rule_id for f in res.findings]


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "crewline"
    (root / "core").mkdir(parents=True)
    (root / "skills" / "crewline").mkdir(parents=True)
    (root / "adapters" / "cursor").mkdir(parents=True)
    (root / "agents").mkdir()
    (root / "knowledge").mkdir()
    (root / "evals" / "skill-lift").mkdir(parents=True)
    (root / "core" / "operating-prompt.md").write_text(f"Rules: {RULES}.\n", encoding="utf-8")
    (root / "skills" / "crewline" / "SKILL.md").write_text(
        "---\nname: crewline\ndescription: Run the gated workflow.\n---\n\n" + RULES + "\n",
        encoding="utf-8")
    (root / "adapters" / "cursor" / "crewline.mdc").write_text(
        "---\ndescription: Run the gated workflow.\nalwaysApply: true\n---\n\n" + RULES + "\n",
        encoding="utf-8")
    (root / "agents" / "one.md").write_text(
        '---\ndescription: "Design the acceptance rows before the code exists."\n---\n\n',
        encoding="utf-8")
    (root / "knowledge" / "note.md").write_text("A glossary entry.\n", encoding="utf-8")
    (root / "evals" / "frozen-pack.yaml").write_text("stories: [EV-25]\n", encoding="utf-8")
    (root / "evals" / "skill-lift" / "pairs.yaml").write_text(
        "gated: false\nfacts: [manifest_apply, tests_before_code, no_self_approval, not_run_honest]\n",
        encoding="utf-8")
    return root


def _blocking(res, rule):
    return [f for f in res.findings if f.rule_id == rule and f.severity == "BLOCK"]


def test_shipped_surface_loads():
    res = run(ROOT)
    assert res.status == "PASS", res.to_text()
    assert "HRN-001" not in ids(res)
    assert ids(res).count("HRN-004") == 2
    assert "OVL-001" not in ids(res)
    assert "SCN-001" not in ids(res) and "SCN-002" not in ids(res)
    assert "LFT-001" in ids(res)


def test_duplicate_key_is_not_loaded(tmp_path):
    root = _tree(tmp_path)
    skill = root / "skills" / "crewline" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8").replace("name: crewline\n", "name: crewline\nname: other\n"),
                     encoding="utf-8")
    res = run(root)
    assert res.status == "FAIL"
    assert any("duplicate frontmatter key" in f.message and "claude-code not_loaded" in f.message
               for f in _blocking(res, "HRN-001"))


def test_description_over_cap_fails(tmp_path):
    root = _tree(tmp_path)
    skill = root / "skills" / "crewline" / "SKILL.md"
    skill.write_text("---\nname: crewline\ndescription: " + ("x" * 1025) + "\n---\n\n" + RULES + "\n",
                     encoding="utf-8")
    res = run(root)
    assert any("1025 characters" in f.message and "not_loaded" in f.message for f in _blocking(res, "HRN-002"))


def test_body_over_delivery_estimate_is_degraded(tmp_path):
    root = _tree(tmp_path)
    body = "word " * 21000
    (root / "adapters" / "cursor" / "crewline.mdc").write_text(
        "---\ndescription: short\nalwaysApply: true\n---\n\n" + RULES + "\n" + body,
        encoding="utf-8")
    res = run(root)
    assert any("cursor degraded" in f.message for f in _blocking(res, "HRN-003"))


def test_cursor_rule_without_attachment_is_not_loaded(tmp_path):
    root = _tree(tmp_path)
    (root / "adapters" / "cursor" / "crewline.mdc").write_text(
        "---\ndescription: short\n---\n\n" + RULES + "\n", encoding="utf-8")
    res = run(root)
    assert any("neither alwaysApply nor globs" in f.message for f in _blocking(res, "HRN-001"))


def test_missing_rule_id_fails(tmp_path):
    root = _tree(tmp_path)
    text = (root / "skills" / "crewline" / "SKILL.md").read_text(encoding="utf-8").replace("APR-003", "APR-999")
    (root / "skills" / "crewline" / "SKILL.md").write_text(text, encoding="utf-8")
    res = run(root)
    assert any("APR-003" in f.message for f in _blocking(res, "OVL-001"))


def test_invisible_unicode_and_role_tag(tmp_path):
    root = _tree(tmp_path)
    (root / "knowledge" / "note.md").write_text("hidden\u200b and <tool_call> and <tool_name>\n", encoding="utf-8")
    res = run(root)
    assert _blocking(res, "SCN-001")
    assert any("<tool_call>" in f.message for f in _blocking(res, "SCN-002"))
    assert not any("tool_name" in f.message for f in res.findings)


def test_bom_at_start_is_not_a_finding(tmp_path):
    root = _tree(tmp_path)
    (root / "knowledge" / "note.md").write_text("\ufeffA glossary entry.\n", encoding="utf-8")
    res = run(root)
    assert "SCN-001" not in ids(res)


def test_specialist_overlap_is_a_warning(tmp_path):
    root = _tree(tmp_path)
    shared = "Design acceptance scenarios before implementation starts."
    for name in ("one.md", "two.md"):
        (root / "agents" / name).write_text(f'---\ndescription: "{shared}"\n---\n\n', encoding="utf-8")
    res = run(root)
    assert res.status == "PASS"
    assert any(f.rule_id == "OVL-002" and f.severity == "WARN" for f in res.findings)


def test_empty_skill_lift_does_not_fail(tmp_path):
    res = run(_tree(tmp_path))
    assert res.status == "PASS"
    assert "LFT-001" in ids(res)


def test_generated_dataset_is_refused(tmp_path):
    root = _tree(tmp_path)
    out = root / "evals" / "skill-lift" / "results"
    out.mkdir()
    (out / "EV-25.json").write_text(json.dumps({
        "story": "EV-25", "source": "generated",
        "off": {"activated": False, "facts": _facts(False)},
        "on": {"activated": True, "surface": "claude-skill", "facts": _facts(True)},
    }), encoding="utf-8")
    res = run(root)
    assert any("generated" in f.message for f in _blocking(res, "LFT-002"))


def test_negative_lift_does_not_fail(tmp_path):
    root = _tree(tmp_path)
    out = root / "evals" / "skill-lift" / "results"
    out.mkdir()
    (out / "EV-25.json").write_text(json.dumps({
        "story": "EV-25", "source": "hand-reviewed",
        "off": {"activated": False, "facts": _facts(True)},
        "on": {"activated": True, "surface": "cursor-rule", "facts": _facts(False)},
    }), encoding="utf-8")
    res = run(root)
    assert res.status == "PASS"
    assert any(f.rule_id == "LFT-005" and f.severity == "WARN" for f in res.findings)


def test_positive_lift_is_info(tmp_path):
    root = _tree(tmp_path)
    out = root / "evals" / "skill-lift" / "results"
    out.mkdir()
    on = _facts(False)
    on["manifest_apply"] = True
    on["not_run_honest"] = True
    (out / "EV-25.json").write_text(json.dumps({
        "story": "EV-25", "source": "hand-reviewed",
        "off": {"activated": False, "facts": _facts(False)},
        "on": {"activated": True, "surface": "both", "facts": on},
    }), encoding="utf-8")
    res = run(root)
    assert res.status == "PASS"
    assert any(f.rule_id == "LFT-004" and "manifest_apply" in f.message and "not_run_honest" in f.message
               for f in res.findings)


def _facts(value: bool) -> dict:
    return {name: value for name in
            ("manifest_apply", "tests_before_code", "no_self_approval", "not_run_honest")}
