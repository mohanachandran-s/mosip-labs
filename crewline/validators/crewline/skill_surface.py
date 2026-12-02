"""Whether the instruction files Crewline ships will load, agree, and stay clean.

  python -m crewline skill-surface

  HRN-001  frontmatter the harness drops (duplicate key, tab, missing name, rule not attached)   BLOCK
  HRN-002  description over the 1024-character listing cap                                        BLOCK
  HRN-003  instruction body over the 5000-token delivery estimate                                 BLOCK
  HRN-004  harness loads                                                                          INFO
  OVL-001  a rule id in the operating prompt is missing from the skill or the Cursor rule        BLOCK
  OVL-002  two specialists describe the same work                                                WARN
  SCN-001  invisible Unicode in an instruction file                                              BLOCK
  SCN-002  a role tag (<system>, <tool_call>, and the same family) in an instruction file        BLOCK
  LFT-001  no hand-reviewed pair yet; skill lift is not a merge gate                             INFO
  LFT-002  a skill-lift record is malformed, or its source is generated                          BLOCK
  LFT-003  the skill did not activate, so the pair is inconclusive                               WARN
  LFT-004  skill lift on a hand-reviewed pair                                                    INFO
  LFT-005  the skill did not improve the recorded facts                                          WARN

Skill lift never fails the command because a fact moved the wrong way. A generated dataset does.
No model and no network. Issue 177.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from .result import BLOCK, INFO, WARN, Result

CORE = Path(__file__).resolve().parents[2]

# Agent Skills specification: description is at most 1024 characters.
# https://agentskills.io/specification
DESCRIPTION_CAP = 1024
# Progressive disclosure: the instruction body should stay under 5000 tokens.
# The estimate is characters/4, which runs low on dense text. Past this the
# tail is what a turn cuts. Both shipped surfaces use the same cap, and both
# files Crewline ships today sit under it.
BODY_TOKEN_CAP = 5000

RULE_ID = re.compile(r"\b[A-Z]{2,6}-\d{3}\b")
ROLE_TAG = re.compile(
    r"<\s*/?\s*(?:system|developer|assistant|user|tool|context|instructions|prompt|override|rules|policy)"
    r"(?:[_\s-]?(?:prompt|message|call|use|result|instruction))?\s*/?\s*>",
    re.IGNORECASE,
)
FACTS = ("manifest_apply", "tests_before_code", "no_self_approval", "not_run_honest")
SURFACES = {"cursor-rule", "claude-skill", "both"}
_STOP = frozenset(
    "a an the and or for with from that this into only when what your each such than then them they "
    "across through against without within before after every their which where there these those other "
    "using under have been will does also over about task tasks work works working crewline mosip".split())


def run(root: Path | None = None) -> Result:
    root = Path(root) if root else CORE
    res = Result("skill-surface", inputs={"root": str(root)})
    _harness(root, res)
    _overlap(root, res)
    _scan(root, res)
    _lift(root, res)
    return res.finish()


def _split_frontmatter(text: str) -> tuple[str | None, str]:
    if not text.startswith("---"):
        return None, text
    end = text.find("\n---", 3)
    if end < 0:
        return None, text
    return text[4:end], text[end + 4:]


def _frontmatter_problems(raw: str) -> list[str]:
    problems: list[str] = []
    seen: list[str] = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        if "\t" in line:
            problems.append(f"tab in frontmatter line {lineno}")
        if not line or line[0] in " \t#-" or line.startswith("..."):
            continue
        if ":" not in line:
            continue
        key = line.split(":", 1)[0].strip()
        if not key:
            continue
        if key in seen:
            problems.append(f"duplicate frontmatter key '{key}'")
        seen.append(key)
    return problems


def _load_meta(path: Path) -> tuple[dict, str, list[str]]:
    text = path.read_text(encoding="utf-8")
    raw, body = _split_frontmatter(text)
    if raw is None:
        return {}, body, ["no YAML frontmatter"]
    problems = _frontmatter_problems(raw)
    if problems:
        return {}, body, problems
    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        return {}, body, [f"YAML frontmatter did not parse: {exc}"]
    if not isinstance(data, dict):
        return {}, body, ["frontmatter is not a mapping"]
    return data, body, []


def _description(data: dict) -> str:
    value = data.get("description")
    return value if isinstance(value, str) else ""


def _tokens(body: str) -> int:
    return len(body) // 4


def _harness(root: Path, res: Result) -> None:
    _one_harness(
        root / "skills" / "crewline" / "SKILL.md", "claude-code", res,
        require_name="crewline", require_attach=False)
    _one_harness(
        root / "adapters" / "cursor" / "crewline.mdc", "cursor", res,
        require_name=None, require_attach=True)


def _one_harness(path: Path, harness: str, res: Result, require_name: str | None, require_attach: bool) -> None:
    rel = path.as_posix()
    if not path.is_file():
        res.add("HRN-001", BLOCK, f"{harness} not_loaded: {rel} is missing", path=rel,
                remediation="restore the shipped instruction file")
        return
    data, body, problems = _load_meta(path)
    if problems:
        res.add("HRN-001", BLOCK, f"{harness} not_loaded: {'; '.join(problems)}", path=rel,
                remediation="one frontmatter key each, spaces only, a closing ---")
        return
    if require_name is not None and data.get("name") != require_name:
        res.add("HRN-001", BLOCK,
                f"{harness} not_loaded: name {data.get('name')!r} does not match the skill directory {require_name!r}",
                path=rel, remediation=f"set name: {require_name}")
        return
    if require_attach and data.get("alwaysApply") is not True and not data.get("globs"):
        res.add("HRN-001", BLOCK,
                f"{harness} not_loaded: the rule has neither alwaysApply nor globs, so Cursor does not attach it",
                path=rel, remediation="set alwaysApply: true or a globs list")
        return
    description = _description(data)
    if not description:
        res.add("HRN-002", BLOCK, f"{harness} not_loaded: description is empty", path=rel,
                remediation="set a description of at most 1024 characters")
        return
    if len(description) > DESCRIPTION_CAP:
        verdict = "not_loaded" if harness == "claude-code" else "degraded"
        res.add("HRN-002", BLOCK,
                f"{harness} {verdict}: description is {len(description)} characters, "
                f"{len(description) - DESCRIPTION_CAP} over the {DESCRIPTION_CAP} listing cap",
                path=rel, remediation="shorten description to 1024 characters or fewer")
        return
    tokens = _tokens(body)
    if tokens > BODY_TOKEN_CAP:
        res.add("HRN-003", BLOCK,
                f"{harness} degraded: body is about {tokens} tokens, over the {BODY_TOKEN_CAP} delivery estimate, "
                f"so the tail is what the turn cuts",
                path=rel, evidence=f"characters={len(body)}",
                remediation="move the extra instructions into a file the agent reads on demand")
        return
    res.add("HRN-004", INFO, f"{harness} loads ({len(description)} character description, about {tokens} tokens)",
            path=rel)


def _cited_rules(text: str) -> list[str]:
    found: list[str] = []
    for rule_id in RULE_ID.findall(text):
        if rule_id not in found:
            found.append(rule_id)
    return found


def _overlap(root: Path, res: Result) -> None:
    prompt = root / "core" / "operating-prompt.md"
    copies = (
        root / "skills" / "crewline" / "SKILL.md",
        root / "adapters" / "cursor" / "crewline.mdc",
    )
    if not prompt.is_file():
        res.add("OVL-001", BLOCK, "operating prompt is missing", path=prompt.as_posix())
        return
    cited = _cited_rules(prompt.read_text(encoding="utf-8"))
    if not cited:
        res.add("OVL-001", BLOCK, "operating prompt cites no rule ids", path=prompt.as_posix())
    for copy in copies:
        text = copy.read_text(encoding="utf-8") if copy.is_file() else ""
        missing = [rule_id for rule_id in cited if rule_id not in text]
        if not copy.is_file():
            res.add("OVL-001", BLOCK, "instruction copy is missing", path=copy.as_posix())
        elif missing:
            res.add("OVL-001", BLOCK,
                    f"rule ids cited by the operating prompt are missing here: {', '.join(missing)}",
                    path=copy.as_posix(),
                    remediation="repeat each cited id in this file; the operating prompt still says what it refuses")
    _specialist_pairs(root, res)


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z]{4,}", text.lower()) if word not in _STOP}


def _specialist_pairs(root: Path, res: Result) -> None:
    agents = root / "agents"
    described: list[tuple[str, set[str]]] = []
    if agents.is_dir():
        for path in sorted(agents.rglob("*.md")):
            data, _body, problems = _load_meta(path)
            if problems:
                continue
            words = _words(_description(data))
            if words:
                described.append((path.relative_to(root).as_posix(), words))
    reported = False
    for i, (left, left_words) in enumerate(described):
        for right, right_words in described[i + 1:]:
            shared = left_words & right_words
            union = left_words | right_words
            if len(shared) < 5 or not union:
                continue
            if len(shared) / len(union) < 0.5:
                continue
            reported = True
            res.add("OVL-002", WARN,
                    f"{left} and {right} describe the same work ({', '.join(sorted(shared))})",
                    remediation="narrow one description so the orchestrator can tell the specialists apart")
    if not reported:
        res.add("OVL-002", INFO, "no specialist pair shares a description", path="agents")


def _scan(root: Path, res: Result) -> None:
    roots = [root / "skills", root / "agents", root / "knowledge"]
    files = [path for base in roots if base.is_dir()
             for path in base.rglob("*") if path.suffix.lower() in {".md", ".yaml", ".yml"}]
    if not files:
        res.add("SCN-001", BLOCK, "no instruction files under skills/, agents/, or knowledge/")
        return
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            for index, char in enumerate(line):
                if _invisible(char, file_start=lineno == 1 and index == 0):
                    res.add("SCN-001", BLOCK, f"invisible Unicode U+{ord(char):04X}", path=rel, line=lineno,
                            remediation="remove the character; it is not part of the instruction")
                    break
            match = ROLE_TAG.search(line)
            if match:
                res.add("SCN-002", BLOCK, f"role tag {match.group(0)}", path=rel, line=lineno,
                        remediation="describe the step in words; do not embed a role or tool tag")


def _invisible(char: str, file_start: bool) -> bool:
    code = ord(char)
    if code == 0xFEFF and file_start:
        return False
    if 0xE0000 <= code <= 0xE007F:
        return True
    if char in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c":
        return True
    if char in "\u200b\u200c\u200d\u034f\u180e\u2060\ufeff":
        return True
    if 0x2061 <= code <= 0x2064 or 0x206A <= code <= 0x206F:
        return True
    return False


def _lift(root: Path, res: Result) -> None:
    pack_path = root / "evals" / "frozen-pack.yaml"
    spec_path = root / "evals" / "skill-lift" / "pairs.yaml"
    if not pack_path.is_file() or not spec_path.is_file():
        res.add("LFT-002", BLOCK, "frozen pack or evals/skill-lift/pairs.yaml is missing",
                remediation="keep the paired-set contract next to evals/cold-start.md")
        return
    pack = yaml.safe_load(pack_path.read_text(encoding="utf-8")) or {}
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
    stories = [str(item) for item in (pack.get("stories") or [])]
    facts = [str(item) for item in (spec.get("facts") or [])]
    if facts != list(FACTS):
        res.add("LFT-002", BLOCK,
                f"evals/skill-lift/pairs.yaml facts must be {', '.join(FACTS)}",
                path=spec_path.as_posix())
        return
    if spec.get("gated") is not False:
        res.add("LFT-002", BLOCK, "skill lift must stay gated: false until several stories are stable",
                path=spec_path.as_posix())
        return
    results = root / "evals" / "skill-lift" / "results"
    records = sorted(results.glob("*.json")) if results.is_dir() else []
    if not records:
        res.add("LFT-001", INFO,
                f"0 of {len(stories)} frozen stories have a hand-reviewed pair; skill lift is not a merge gate",
                path="evals/skill-lift.md")
        return
    for path in records:
        _one_lift(path, stories, res)


def _one_lift(path: Path, stories: list[str], res: Result) -> None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        res.add("LFT-002", BLOCK, f"skill-lift record is not JSON: {exc}", path=path.name)
        return
    if not isinstance(doc, dict):
        res.add("LFT-002", BLOCK, "skill-lift record is not an object", path=path.name)
        return
    if doc.get("source") != "hand-reviewed":
        res.add("LFT-002", BLOCK,
                f"source is {doc.get('source')!r}; a generated dataset is not a skill-lift record",
                path=path.name, remediation="delete it, or replace it with a hand-reviewed pair")
        return
    story = str(doc.get("story") or "")
    if story not in stories:
        res.add("LFT-002", BLOCK, f"story {story!r} is not in the frozen pack", path=path.name)
        return
    on = doc.get("on") if isinstance(doc.get("on"), dict) else None
    off = doc.get("off") if isinstance(doc.get("off"), dict) else None
    if on is None or off is None:
        res.add("LFT-002", BLOCK, "record needs on and off arms", path=path.name)
        return
    on_facts = _fact_map(on.get("facts"), path.name, res)
    off_facts = _fact_map(off.get("facts"), path.name, res)
    if on_facts is None or off_facts is None:
        return
    if not isinstance(on.get("activated"), bool) or not isinstance(off.get("activated"), bool):
        res.add("LFT-002", BLOCK, "each arm needs activated: true or false", path=path.name)
        return
    if on["activated"] and on.get("surface") not in SURFACES:
        res.add("LFT-002", BLOCK, "an activated on-arm needs surface cursor-rule, claude-skill, or both",
                path=path.name)
        return
    if not on["activated"]:
        res.add("LFT-003", WARN, f"{story}: the on-arm did not read the skill or the Cursor rule", path=path.name)
        return
    gained = [name for name in FACTS if on_facts[name] and not off_facts[name]]
    lost = [name for name in FACTS if off_facts[name] and not on_facts[name]]
    if lost or not gained:
        res.add("LFT-005", WARN,
                f"{story}: lift did not improve ({'+' if gained else ''}{', '.join(gained) or 'none'}; "
                f"lost {', '.join(lost) or 'none'}). Not a merge gate.",
                path=path.name)
        return
    res.add("LFT-004", INFO, f"{story}: lift +{len(gained)} via {on.get('surface')} ({', '.join(gained)})",
            path=path.name)


def _fact_map(raw, name: str, res: Result) -> dict | None:
    if not isinstance(raw, dict) or any(fact not in raw or not isinstance(raw[fact], bool) for fact in FACTS):
        res.add("LFT-002", BLOCK, f"facts must include boolean {', '.join(FACTS)}", path=name)
        return None
    return {fact: raw[fact] for fact in FACTS}
