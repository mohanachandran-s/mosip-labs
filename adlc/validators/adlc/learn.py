"""The person learns the change: a lesson per task, their own answers, and what they know per module.

  adlc learn show                                    what the person answered, and the questions that wait
  adlc learn check                                   the lesson is complete and its code references exist
  adlc learn level --level new|some|well|off         how well the person knows this module (their words)
  adlc learn answer --question q1 --text "..."       answer a question asked on the board

The agent writes `<task>/learn/lesson.yaml` (templates/lesson.yaml). The person reads it on the Learn tab of `adlc ui`.
Their answers are in `<task>/learn/learner.json`; the level and what they can do are kept per module in
`<ADLC_HOME or ~/.adlc>/learning.json`. Both stay on this machine. Nothing here blocks a transition or grades anyone.

  LSN-001  a plan or a commit is near and the person has no lesson for it        WARN
  LSN-002  the lesson cannot be read, or a part is missing                       BLOCK in `learn check`, else WARN
  LSN-003  the lesson names code that is not there                               BLOCK in `learn check`, else WARN
  LSN-004  the person asked a question that has no answer yet                    WARN
  LSN-005  the lesson, the level and the answers                                 INFO
  LSN-006  how well the person knows this module is not recorded                 WARN
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .result import BLOCK, INFO, WARN, Result
from .version import started_on

SINCE = "1.9.0"
LEVELS = ("new", "some", "well", "off")
STAGES = ("plan", "built")
PARTS = ("start", "picture", "example", "decide", "explain", "ask")
# a change someone has to own; a version bump, a document or a review round teaches too little for its cost
TAUGHT = {"feature", "bug-fix", "refactor", "database-migration", "dependency-upgrade", "service-consolidation",
          "test-automation"}
# leaving this state -> what the lesson must cover by then
DUE = {"IMPLEMENTATION_PLAN": "plan", "QUALITY_GATE": "built"}
MAX_TEXT = 4000
MAX_LINES = 40
CODE_EXT = (".java", ".kt", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".cs", ".rb", ".sql", ".feature", ".html", ".css")

# What each state means, for someone who has never seen the workflow. No tokens: the page shows it as it is.
STATES = {
    "S0_BOOTSTRAP_CHECK": "Checking that the tools this work needs are installed.",
    "INTAKE": "Deciding what kind of work this is. That sets which steps it must pass.",
    "INPUT_VALIDATION": "Checking the ticket and that the request is clear enough to start.",
    "REQUIREMENT_ANALYSIS": "Turning the request into a list of results that can each be tested.",
    "ACCEPTANCE_REVIEW": "Checking that the list of results is complete, before anyone designs for it.",
    "IMPACT_ANALYSIS": "Finding every part of the system this change touches, so nothing is missed.",
    "DESIGN": "Choosing how to solve it, starting from the simplest way that works.",
    "TESTCASE_DESIGN": "Writing the test cases first, so the code is built to pass them.",
    "TESTCASE_REVIEW": "Checking that the test cases would really catch a mistake.",
    "IMPLEMENTATION_PLAN": "Listing the files to change and in what order. You approve this before code is written.",
    "GITHUB_PLANNING": "Setting up the ticket's subtasks.",
    "REPO_READY": "Creating a separate branch, so your own checkout stays as it is.",
    "IMPLEMENTATION": "Writing the code and its tests, only in the files the plan names.",
    "DETERMINISTIC_VALIDATION": "Running automatic checks on the code: build, style and known mistakes.",
    "UNIT_INTEGRATION_TEST": "Running the module's own tests on the change.",
    "IMPLEMENTATION_REVIEW": "A reviewer who did not write the code reads it.",
    "FRESH_CONTEXT_REVIEW": "A second reviewer reads it without seeing the first review.",
    "SYSTEM_TEST_EXECUTION": "Running the change as a real service and testing it from outside.",
    "FAILURE_TRIAGE": "A test failed. Finding out whether the code, the test or the environment is wrong.",
    "QUALITY_GATE": "Checking that every required check has proof.",
    "COMMIT_PR": "Preparing the commit and the pull request. You approve before anything is pushed.",
    "PR_CLOSEOUT": "The pull request is open. Following its checks and review comments.",
    "RELEASE_READINESS": "Checking that the change can be released, and undone if needed.",
    "AUTHORIZED_DEPLOYMENT": "Deploying, after your approval.",
    "POST_DEPLOYMENT_VALIDATION": "Checking that the deployed change works.",
    "KNOWLEDGE_UPDATE": "Saving what this work taught, for the next task.",
    "FINAL_REPORT": "Writing the report of what was done and what is left.",
    "DONE": "Finished.",
    "WAITING_FOR_USER": "Waiting for your answer.",
    "S_ESCALATE": "Stopped. The next step is a person's decision.",
    "BLOCKED": "Stopped. Something outside this task has to change first.",
}


def _folder(manifest_path: str | Path) -> Path:
    return Path(manifest_path).resolve().parent / "learn"


def lesson_path(manifest_path: str | Path) -> Path:
    return _folder(manifest_path) / "lesson.yaml"


def _home_file() -> Path:
    from .version import _home
    return _home() / "learning.json"


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _module(doc: dict) -> str:
    return str((doc.get("scope") or {}).get("module") or "").strip()


def learner(manifest_path: str | Path) -> dict:
    data = _read_json(_folder(manifest_path) / "learner.json")
    for key, kind in (("done", dict), ("picks", dict), ("can", dict), ("questions", list),
                      ("review", dict)):
        if not isinstance(data.get(key), kind):
            data[key] = kind()
    data["questions"] = [q for q in data["questions"] if isinstance(q, dict) and q.get("id") and q.get("text")]
    return data


def knowledge() -> dict:
    """{module: {level, can: {what: task}, tasks: {task: title}}}"""
    rows = _read_json(_home_file()).get("modules")
    return {k: v for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}


def level(doc: dict) -> str:
    """The person's level in this task's module; '' when they were never asked."""
    found = (knowledge().get(_module(doc)) or {}).get("level")
    return found if found in LEVELS else ""


def waiting(manifest_path: str | Path) -> list[dict]:
    """Questions for the session: no answer yet, and the page's own helper (tutor.py) is not on them."""
    from .tutor import busy
    return [q for q in learner(manifest_path)["questions"] if not q.get("answer") and not busy(q)]


def news(manifest_path: str | Path) -> str:
    """Questions the working session has not heard of yet, for the hook after a shell command; each is told once.
    SPLIT-HOTLIST's first question waited for the next state move, which can be hours away."""
    if not any(not q.get("told_at") for q in waiting(manifest_path)):
        return ""                                          # the usual case: no lock, no write
    from .records import manifest_lock
    file = _folder(manifest_path) / "learner.json"
    with manifest_lock(str(file)):
        data = learner(manifest_path)
        due = {q["id"] for q in waiting(manifest_path)}
        fresh = [q for q in data["questions"] if q["id"] in due and not q.get("told_at")]
        for q in fresh:
            q["told_at"] = _now()
        if fresh:
            _write_json(file, data)
    if not fresh:
        return ""
    return ("The person asked on the Learn board: " + "; ".join(f"{q['id']} \"{str(q['text'])[:300]}\"" for q in fresh)
            + ". Answer now from the code, in simple words, then go on with the work: "
              "adlc learn answer --question <id> --text <answer>.")


# ---------------------------------------------------------------- lesson

def load(manifest_path: str | Path) -> tuple[dict | None, str]:
    """(lesson, problem). (None, '') when there is none yet."""
    import yaml
    path = lesson_path(manifest_path)
    if not path.is_file():
        return None, ""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return None, f"learn/lesson.yaml cannot be read: {' '.join(str(exc).split())[:200]}"
    if not isinstance(data, dict):
        return None, "learn/lesson.yaml is not a map (templates/lesson.yaml)"
    return data, ""


def _rows(value) -> list[dict]:
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def _steps(lesson: dict) -> list[tuple[str, int, dict]]:
    example = lesson.get("example") if isinstance(lesson.get("example"), dict) else {}
    return [(side, n, step) for side in ("before", "after") for n, step in enumerate(_rows(example.get(side)), 1)]


def _covers(lesson: dict | None, stage: str) -> bool:
    has = str((lesson or {}).get("stage") or "")
    return has in STAGES and STAGES.index(has) >= STAGES.index(stage)


def missing_parts(lesson: dict) -> list[str]:
    out = [k for k in ("title", "problem", "change") if not str(lesson.get(k) or "").strip()]
    if lesson.get("stage") not in STAGES:
        out.append("stage (plan or built)")
    out += [k for k, need in (("picture", ("name", "does")), ("words", ("word", "means")))
            if not _rows(lesson.get(k)) or any(not r.get(f) for r in _rows(lesson.get(k)) for f in need)]
    sides = {side for side, _n, _s in _steps(lesson)}
    out += [f"example.{side}" for side in ("before", "after") if side not in sides]
    out += [f"example.{side} step {n}: title and what" for side, n, s in _steps(lesson)
            if not (s.get("title") and s.get("what"))]
    ids = []
    for n, d in enumerate(_rows(lesson.get("decisions")), 1):
        names = [str(o.get("name")) for o in _rows(d.get("options"))]
        ids.append(str(d.get("id") or ""))
        if not (d.get("id") and d.get("question") and d.get("why")) or len(names) < 2 or str(d.get("chosen")) not in names:
            out.append(f"decision {d.get('id') or n}: id, question, two or more options, chosen (one of them) and why")
    if len(set(ids)) != len(ids):
        out.append("decisions: two share an id")
    if lesson.get("stage") == "built":
        explain = lesson.get("explain") if isinstance(lesson.get("explain"), dict) else {}
        out += [f"explain.{k}" for k in ("question", "answer") if not explain.get(k)]
        out += [k for k in ("risks", "debug", "can_do") if not lesson.get(k)]
    return out


def _roots(doc: dict) -> list[tuple[str, Path]]:
    rows = _rows((doc.get("scope") or {}).get("repositories"))
    return [(str(r.get("name") or ""), Path(r["path"])) for r in rows if r.get("path") and Path(r["path"]).is_dir()]


def _span(lines) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", str(lines or ""))
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2) or a)
    return (a, b) if 1 <= a <= b else None


def snippet(doc: dict, code: dict, before: bool = False) -> dict:
    """The lines a step points at: {path, lines, text} or {path, lines, problem}. `before` reads the task's base commit.

    Only files inside the task's repositories. A file that is not source (properties, yaml, .env) is read from the last
    commit, never from disk: a local run may have merged real credentials into the working copy (creds merge)."""
    import subprocess
    from .brief import _base_commit
    rel = str(code.get("path") or "").replace("\\", "/").strip()
    out = {"path": rel, "lines": str(code.get("lines") or "")}
    span = _span(code.get("lines"))
    if not rel or span is None:
        return {**out, "problem": "a code reference needs path and lines (12 or 12-20)"}
    if rel.startswith("/") or re.match(r"[A-Za-z]:", rel) or ".." in rel.split("/"):
        return {**out, "problem": f"{rel} is not a path inside the repository"}
    want = str(code.get("repo") or "")
    data = None
    for name, root in _roots(doc):
        if want and want != name:
            continue
        base = _base_commit(doc, str(root)) if before else ""
        if before and not base:
            continue
        if before or not rel.lower().endswith(CODE_EXT):
            r = subprocess.run(["git", "-C", str(root), "show", f"{base or 'HEAD'}:{rel}"], capture_output=True)
            data = r.stdout if r.returncode == 0 else None
        else:
            file = (root / rel).resolve()
            data = file.read_bytes() if file.is_relative_to(root.resolve()) and file.is_file() else None
        if data is not None:
            break
    if data is None:
        return {**out, "problem": f"{rel} is not in {'the base commit' if before else 'the change'}"}
    rows = data.decode("utf-8", "replace").splitlines()
    if span[0] > len(rows):
        return {**out, "problem": f"{rel} has {len(rows)} lines, not {span[0]}"}
    text = "\n".join(rows[span[0] - 1:min(span[1], span[0] + MAX_LINES - 1)])
    return {**out, "from": span[0], "text": text}


def _bad_code(doc: dict, lesson: dict) -> list[str]:
    out = []
    for side, n, step in _steps(lesson):
        if isinstance(step.get("code"), dict):
            got = snippet(doc, step["code"], side == "before")
            if got.get("problem"):
                out.append(f"example.{side} step {n}: {got['problem']}")
    return out


# ---------------------------------------------------------------- the person's side (the page)

def request_text(doc: dict) -> str:
    """What to paste in the task's chat when no reminder will ask the agent for a lesson; '' when one will."""
    order = list(STATES)
    state = str(doc.get("resume_state") or doc.get("current_state") or "") \
        if doc.get("current_state") in ("WAITING_FOR_USER", "S_ESCALATE", "BLOCKED") else str(doc.get("current_state") or "")
    at = order.index(state) if state in order else 0
    if doc.get("task_type") not in TAUGHT or (started_on(doc, SINCE) and at <= order.index("IMPLEMENTATION_PLAN")):
        return ""
    stage = "built" if at > order.index("IMPLEMENTATION") else "plan"
    known = {"some": "I know some of this module.", "well": "I know this module well."}.get(
        level(doc), "I'm new to this module.")
    return (f"Write the Learn lesson for task {doc.get('task_id')} from templates/lesson.yaml, stage {stage}. {known} "
            "Run adlc learn check when done.")


def _older(stamp, changed: float) -> bool:
    """`stamp` was written before the lesson changed (whole seconds: stamps have no fraction)."""
    try:
        return datetime.fromisoformat(str(stamp)).timestamp() < int(changed)
    except ValueError:
        return False


def view(manifest_path: str | Path, doc: dict) -> dict:
    lesson, problem = load(manifest_path)
    if lesson is not None:
        lesson = json.loads(json.dumps(lesson, default=str))       # YAML dates are not JSON
        for side, _n, step in _steps(lesson):
            if isinstance(step.get("code"), dict):
                step["code"] = snippet(doc, step["code"], side == "before")
        problem = "; ".join(missing_parts(lesson))
    from . import tutor, whatchanged
    mine = learner(manifest_path)
    changed = lesson_path(manifest_path).stat().st_mtime if lesson is not None else 0
    for q in mine["questions"]:
        q["thinking"] = tutor.busy(q)
        q["stale"] = bool(q.get("answer")) and _older(q.get("answered_at"), changed)
    if mine["review"].get("on") != mine.get("explain"):
        mine["review"] = {}                               # feedback on an earlier text
    if mine["review"]:
        mine["review"]["thinking"] = tutor.busy(mine["review"])
        mine["review"]["stale"] = _older(mine["review"].get("at"), changed)
    state = str(doc.get("current_state") or "")
    return {"module": _module(doc), "level": level(doc), "state": state, "meaning": STATES.get(state, ""),
            "progress": whatchanged.progress(manifest_path, doc), "changes": whatchanged.view(doc),
            "lesson": lesson, "problem": problem, "learner": mine, "knowledge": knowledge(),
            "helper": bool(tutor.command()),
            "due": doc.get("task_type") in TAUGHT, "request": request_text(doc),
            "older": not started_on(doc, SINCE),
            "ask": f"Answer my waiting questions on the Learn board for task {doc.get('task_id')}, in simple words "
                   "(adlc learn show, then adlc learn answer)."}


def set_level(doc: dict, value: str) -> str:
    """'' or the problem."""
    module = _module(doc)
    if value not in LEVELS:
        return "level is one of " + ", ".join(LEVELS)
    if not module:
        return "the task has no scope.module"
    from .records import manifest_lock
    _home_file().parent.mkdir(parents=True, exist_ok=True)
    with manifest_lock(str(_home_file())):
        rows = knowledge()
        rows.setdefault(module, {})["level"] = value
        _write_json(_home_file(), {"modules": rows})
    return ""


def _remember(doc: dict, what: str, on: bool, title: str) -> None:
    from .records import manifest_lock
    _home_file().parent.mkdir(parents=True, exist_ok=True)
    task_id = str(doc.get("task_id") or "")
    with manifest_lock(str(_home_file())):
        rows = knowledge()
        row = rows.setdefault(_module(doc) or "other", {})
        can = row.setdefault("can", {})
        if on:
            can[what] = task_id
            row.setdefault("tasks", {})[task_id] = title
        elif can.get(what) == task_id:
            can.pop(what)
        _write_json(_home_file(), {"modules": rows})


def save(manifest_path: str | Path, doc: dict, body: dict) -> str:
    """One thing the person did on the page. '' or the problem."""
    from .records import manifest_lock
    kind, key = str(body.get("kind") or ""), str(body.get("key") or "")
    text = str(body.get("text") or "").strip()
    if len(text) > MAX_TEXT:
        return f"keep it under {MAX_TEXT} characters"
    if kind == "level":
        return set_level(doc, text)
    lesson = load(manifest_path)[0] or {}
    folder = _folder(manifest_path)
    folder.mkdir(parents=True, exist_ok=True)
    with manifest_lock(str(folder / "learner.json")):
        data = learner(manifest_path)
        if kind == "part" and key in PARTS:
            data["done"][key] = _now()
        elif kind == "pick" and key in {str(d.get("id")) for d in _rows(lesson.get("decisions"))}:
            data["picks"][key] = text
            data["done"]["decide"] = _now()
        elif kind == "explain":
            data["explain"] = text
            if text:
                data["done"]["explain"] = _now()
        elif kind == "ask" and text:
            taken = [int(q["id"][1:]) for q in data["questions"] if re.fullmatch(r"q\d+", str(q["id"]))]
            data["questions"].append({"id": f"q{max(taken, default=0) + 1}", "text": text, "asked_at": _now(),
                                      "state": doc.get("current_state") or ""})
        elif kind == "can" and key in [str(c) for c in lesson.get("can_do") or []]:
            on = bool(body.get("on"))
            data["can"][key] = on
            _remember(doc, key, on, str(lesson.get("title") or ""))
        else:
            return f"unknown {kind or 'kind'} {key}".strip()
        _write_json(folder / "learner.json", data)
    return ""


# ---------------------------------------------------------------- the agent's side

def on_transition(manifest_path: str, doc: dict, to_state: str, res: Result) -> None:
    """Reminders only: a lesson never stops the work."""
    asked = waiting(manifest_path)                     # a question is answered on every task, whatever its version
    if asked:
        res.add("LSN-004", WARN, f"{len(asked)} question(s) from the person on the Learn board: "
                + "; ".join(f"{q['id']} {q['text'][:120]}" for q in asked[:3]),
                remediation="answer from the code, in simple words: adlc learn answer --question <id> --text <answer>")
    if not started_on(doc, SINCE):
        return
    stage = DUE.get(str(doc.get("current_state") or ""))
    if not stage or doc.get("task_type") not in TAUGHT or to_state in ("WAITING_FOR_USER", "S_ESCALATE", "BLOCKED"):
        return
    known = level(doc)
    if known == "off":
        return
    if not known:
        res.add("LSN-006", WARN, f"ask the person how well they know {_module(doc) or 'this module'}",
                remediation="adlc learn level --level new|some|well|off (off = no lessons for this module)")
    lesson, problem = load(manifest_path)
    if problem:
        res.add("LSN-002", WARN, problem, remediation="fix it, then adlc learn check")
    elif not _covers(lesson, stage):
        res.add("LSN-001", WARN, "the person has no lesson on " + ("the plan" if stage == "plan" else "the finished change"),
                remediation="write learn/lesson.yaml from templates/lesson.yaml with "
                            f"`stage: {stage}`, then adlc learn check")


def run(action: str, manifest_path: str, level_value: str | None = None, question: str | None = None,
        text: str | None = None) -> Result:
    res = Result(f"learn-{action}", inputs={"manifest": manifest_path})
    try:
        doc = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Result.not_run(f"learn-{action}", f"cannot read manifest: {exc}")
    if action == "level":
        problem = set_level(doc, level_value or "")
        if problem:
            res.add("LSN-002", BLOCK, problem)
        else:
            res.add("LSN-005", INFO, f"{_module(doc)}: {level_value}; later tasks in this module keep it")
        return res.finish()
    if action == "answer":
        from .records import manifest_lock
        folder = _folder(manifest_path)
        if not (text or "").strip() or not (folder / "learner.json").is_file():
            res.add("LSN-002", BLOCK, "pass --question and --text; a question exists once the person asked it")
            return res.finish()
        with manifest_lock(str(folder / "learner.json")):
            data = learner(manifest_path)
            row = next((q for q in data["questions"] if q["id"] == question), None)
            if row is None:
                res.add("LSN-002", BLOCK, f"no question {question}: "
                        + (", ".join(q["id"] for q in data["questions"]) or "none asked"))
                return res.finish()
            row.update(answer=text.strip()[:MAX_TEXT], answered_at=_now())
            _write_json(folder / "learner.json", data)
        res.add("LSN-005", INFO, f"{question} is answered on the Learn board")
        return res.finish()

    lesson, problem = load(manifest_path)
    if action == "check":
        if lesson is None:
            res.add("LSN-002", BLOCK, problem or "no learn/lesson.yaml", remediation="start from templates/lesson.yaml")
            return res.finish()
        for part in missing_parts(lesson):
            res.add("LSN-002", BLOCK, f"the lesson needs {part}")
        for bad in _bad_code(doc, lesson):
            res.add("LSN-003", BLOCK, bad, remediation="point at the file and lines as they are now")
        if not res.findings:
            res.add("LSN-005", INFO, f"the lesson covers: {lesson['stage']}. The person reads it with: adlc ui --learn")
        return res.finish()

    mine = learner(manifest_path)                                    # show
    res.add("LSN-005", INFO, f"level in {_module(doc) or '?'}: {level(doc) or 'not asked'}; lesson: "
            f"{(lesson or {}).get('stage') or problem or 'none'}; parts done: {', '.join(mine['done']) or 'none'}")
    for d in _rows((lesson or {}).get("decisions")):
        pick = mine["picks"].get(str(d.get("id")))
        if pick:
            same = "the same as" if pick == str(d.get("chosen")) else "not"
            res.add("LSN-005", INFO, f"decision {d.get('id')}: they picked '{pick}', {same} the chosen '{d.get('chosen')}'")
    if mine.get("explain"):
        res.add("LSN-005", INFO, f"in their words: {mine['explain'][:500]}")
    for q in mine["questions"]:
        if not q.get("answer"):
            res.add("LSN-004", WARN, f"{q['id']} ({q.get('state') or '?'}): {q['text']}",
                    remediation=f"adlc learn answer --question {q['id']} --text <answer in simple words>")
    return res.finish()
