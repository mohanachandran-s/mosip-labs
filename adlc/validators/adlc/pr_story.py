"""The author's side of the Review page: what a reviewer needs to know, as a folded section for the PR description.

  adlc pr story [--manifest <m>] [--repo-name <name>] [--why <reviewer-why.yaml>] [--out <task>/packets/pr-story.md]

The section is plain YAML inside <details>, so a reviewer without ADLC can read it, and `adlc ui --review <PR link>`
(review_page.py) reads the same text back: there is no second, hidden copy. It is made from the task's lesson
(learn/lesson.yaml), the why lines of the review guide and the gate records. The person's own answers, explanations and
questions (learn/learner.json) are never read here. Nothing is published by this command.

  STY-001  the section was written                                                             INFO
  STY-002  the lesson, or a part a reviewer needs, is missing: the page will say so            WARN
  STY-003  the section holds a possible secret or a path of this computer                      BLOCK, nothing is written
  STY-004  the section is long: a PR description holds 65,536 characters in all                WARN
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import learn
from .result import BLOCK, INFO, WARN, Result

START, END = "<!-- adlc-story-start -->", "<!-- adlc-story-end -->"
LONG = 30000
LOCAL = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|/(?:Users|home)/\w")
# what each gate proves, for someone who has never seen ADLC. A gate that is not here says nothing to a reviewer.
PROOF = {
    "build": "The code builds",
    "unit_tests": "The module's own tests",
    "diff_coverage": "Tests reach the changed lines",
    "component_tests": "Tests of one part with its real neighbours",
    "system_tests": "Tests from outside against the running program",
    "full_regression": "The same tests on the old and the new version, compared",
    "dependency_security": "Known security problems in the libraries",
    "secrets": "No password or key in the change",
    "implementation_review": "Read by an AI reviewer that did not write it",
    "fresh_context_review": "Read by a second AI reviewer that did not see the first review",
}
FOR_REVIEW = {"out_of_scope": "what this change leaves out on purpose", "parts": "what was before and what is after",
              "look_first": "the files that need real thought", "rollback": "how to go back to the old version",
              "not_tested": "what was not tested"}


def _private(text: str) -> str:
    """Why this text must not go into a public description, or ''."""
    from .secrets_scan import PATTERNS, PLACEHOLDER
    if LOCAL.search(text):
        return "a path of this computer"
    for rule, label, pattern in PATTERNS:
        for m in pattern.finditer(text):
            value = (m.groupdict().get("val") or m.group(0)).strip("'\"")
            if rule != "SEC-005" or (len(value) >= 6 and "(" not in value and not PLACEHOLDER.match(value)):
                return f"a possible {label}"
    return ""


def proof(doc: dict) -> list[dict]:
    """[{check, result, note}] from the gate records. Reasons with a local path are left out."""
    allowed = {str(e.get("gate")): str(e.get("reason") or "")
               for e in learn._rows(doc.get("exceptions")) + learn._rows(doc.get("approvals"))
               if e.get("action") == "gate_exception"}
    found = {str(g.get("gate")): g for g in learn._rows(doc.get("gates"))}
    rows = []
    for gate, check in PROOF.items():
        g = found.get(gate)
        status = str((g or {}).get("status") or "")
        if status == "PASS":
            result, note = "passed", ""
        elif gate in allowed:
            result, note = "accepted without it", allowed[gate]
        elif status == "NOT_APPLICABLE":
            result, note = "not needed", str(g.get("rationale") or "")
        elif g:
            result, note = ("not run" if status == "NOT_RUN" else "did not pass"), ""
        else:
            continue
        rows.append({"check": check, "result": result, **({"note": note} if note and not _private(note) else {})})
    return rows


def _step(step: dict, repo: str) -> dict:
    out = {k: str(step[k]) for k in ("title", "what", "simple") if step.get(k)}
    code = step.get("code")
    if isinstance(code, dict) and code.get("path") and str(code.get("repo") or repo) == repo:
        out["code"] = {"path": str(code["path"]), "lines": str(code.get("lines") or "")}
    return out


def story(doc: dict, lesson: dict, repo: dict, commit: str, why: dict[str, str]) -> dict:
    name, example = str(repo.get("name") or ""), lesson.get("example")
    example = example if isinstance(example, dict) else {}
    review = lesson.get("review") if isinstance(lesson.get("review"), dict) else {}
    out = {"adlc_story": 1, "task": str(doc.get("task_id") or ""), "commit": commit}
    out.update({k: str(lesson[k]).strip() for k in ("title", "problem", "change") if lesson.get(k)})
    out.update({k: review[k] for k in ("out_of_scope", "parts", "look_first") if review.get(k)})
    if lesson.get("picture"):
        out["picture"] = lesson["picture"]
    steps = {side: [_step(s, name) for s in learn._rows(example.get(side))] for side in ("before", "after")}
    if any(steps.values()):
        out["example"] = {"title": str(example.get("title") or ""), **steps}
    out.update({k: lesson[k] for k in ("decisions", "risks", "debug") if lesson.get(k)})
    out.update({k: review[k] for k in ("rollback", "not_tested") if review.get(k)})
    out["proof"] = proof(doc)
    if why:
        out["why"] = why
    return json.loads(json.dumps(out, default=str))                # YAML dates become text


def render(data: dict) -> str:
    import yaml

    class Plain(yaml.SafeDumper):                                  # no &anchors: the page refuses them
        def ignore_aliases(self, _data):
            return True
    text = yaml.dump(data, Dumper=Plain, sort_keys=False, allow_unicode=True, width=110).replace("````", "'''")
    return (f"{START}\n<details>\n<summary><b>For reviewers: the story of this change</b> (why, decisions, risks, proof)"
            "</summary>\n\nWritten by the author's ADLC task. With ADLC installed, `adlc ui --review <link of this pull "
            f"request>` shows it as a page and answers questions about the code.\n\n````yaml\n{text}````\n\n"
            f"</details>\n{END}\n")


def _aliases(text: str) -> bool:
    import yaml
    return any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(text, Loader=yaml.SafeLoader))


def read(body: str) -> tuple[dict | None, str]:
    """(story, problem) from a PR description. (None, '') when it has none. Anyone can write a description, so an
    alias (a few lines that unfold to gigabytes) is refused."""
    import yaml
    body = (body or "").replace("\r\n", "\n")
    m = re.search(re.escape(START) + r".*?\n````yaml\n(.*?)\n````\n.*?" + re.escape(END), body, re.S)
    if not m:
        return None, "The section for reviewers in the description is damaged." if START in body else ""
    try:
        data = None if _aliases(m.group(1)) else yaml.safe_load(m.group(1))
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        return None, "The section for reviewers cannot be read: " + " ".join(str(exc).split())[:200]
    if not isinstance(data, dict):
        return None, "The section for reviewers is not in the expected form."
    return json.loads(json.dumps(data, default=str)), ""


def run(manifest_path: str, out: str | None = None, why_file: str | None = None, repo_name: str | None = None) -> Result:
    from . import review_guide
    from .gitio import head
    res = Result("pr-story", inputs={"manifest": manifest_path})
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Result.not_run("pr-story", f"cannot read manifest: {exc}")
    repos = [r for r in learn._rows((doc.get("scope") or {}).get("repositories")) if r.get("path")]
    repo = next((r for r in repos if (r.get("name") == repo_name if repo_name else r.get("role") != "dependency")), None)
    if repo is None:
        return Result.not_run("pr-story", f"no repository {repo_name or ''} in the task's scope".replace("  ", " "))
    packets = Path(manifest_path).resolve().parent / "packets"
    reasons = Path(why_file) if why_file else packets / "reviewer-why.yaml"
    try:
        why = review_guide._load_why(str(reasons)) if why_file or reasons.is_file() else {}
        commit = head(repo["path"])
    except (OSError, ValueError, RuntimeError) as exc:
        return Result.not_run("pr-story", f"cannot read {reasons.name} or the repository: {exc}")
    lesson, problem = learn.load(manifest_path)
    if lesson is None:
        res.add("STY-002", WARN, problem or "no learn/lesson.yaml: the page can show only the files and the proof",
                remediation="write learn/lesson.yaml from templates/lesson.yaml, stage built")
        lesson = {}
    else:
        if lesson.get("stage") != "built":
            res.add("STY-002", WARN, "the lesson still describes the plan, not the finished change",
                    remediation="bring learn/lesson.yaml to stage: built")
        review = lesson.get("review") if isinstance(lesson.get("review"), dict) else {}
        for key, about in FOR_REVIEW.items():
            if not review.get(key):
                res.add("STY-002", WARN, f"the lesson has no review.{key}: {about}",
                        remediation="fill it in learn/lesson.yaml (templates/lesson.yaml); say so when there is none")
    text = render(story(doc, lesson, repo, commit, why))
    for n, line in enumerate(text.splitlines(), 1):
        found = _private(line)
        if found:
            res.add("STY-003", BLOCK, f"line {n} of the section holds {found}: {line.split(':')[0].strip()[:60]}",
                    remediation="reword it in learn/lesson.yaml or reviewer-why.yaml; the description is public")
    if any(f.rule_id == "STY-003" for f in res.findings):
        return res.finish()
    if len(text) > LONG:
        res.add("STY-004", WARN, f"the section has {len(text):,} characters; the whole description may have 65,536",
                remediation="shorten the why lines, or link the full review guide instead")
    target = Path(out) if out else packets / "pr-story.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    res.add("STY-001", INFO, f"written to {target}. Put it at the end of the PR description, in place of an older one")
    return res.finish()
