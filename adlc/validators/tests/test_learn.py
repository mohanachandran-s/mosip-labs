"""1.9.0: a lesson per task, the person's answers, and what they know per module. It reminds, and never blocks."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from adlc import learn, manifest, session, task, ui

CORE = Path(__file__).resolve().parents[2]


def ids(res):
    return {f.rule_id for f in res.findings}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@e.x", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _lesson(**over) -> dict:
    data = yaml.safe_load((CORE / "templates" / "lesson.yaml").read_text(encoding="utf-8"))
    data["example"]["before"][0]["code"] = {"path": "src/guard.py", "lines": "1-2"}
    data["example"]["after"][0]["code"] = {"path": "src/guard.py", "lines": "2"}
    return {**data, **over}


@pytest.fixture
def job(tmp_path, monkeypatch):
    """(manifest path, repo). The base commit has the old code; the working copy has the new code."""
    monkeypatch.setenv("ADLC_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path / "tasks"))
    monkeypatch.delenv("ADLC_TASK_MANIFEST", raising=False)
    repo = tmp_path / "svc"
    (repo / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(repo))
    (repo / "src" / "guard.py").write_text("old one\nold two\n", encoding="utf-8")
    (repo / "app.properties").write_text("db.password=\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    (repo / "src" / "guard.py").write_text("new one\nnew two\nnew three\n", encoding="utf-8")
    doc = task.skeleton("learn-1", "feature")
    doc.update(current_state="IMPLEMENTATION_PLAN", adlc_version="1.9.0")
    doc["scope"] = {"module": "kernel", "repositories": [
        {"name": "svc", "path": str(repo), "baseline_commit": _git(repo, "rev-parse", "HEAD")}]}
    path = tmp_path / "tasks" / "learn-1" / "task-manifest.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path, repo


def _put(path, lesson):
    learn.lesson_path(path).parent.mkdir(exist_ok=True)
    learn.lesson_path(path).write_text(yaml.safe_dump(lesson), encoding="utf-8")


def _post(**body):
    code, _kind, raw = ui.dispatch("POST", "/api/learn", {}, {"id": "learn-1", **body})
    return code, json.loads(raw)["summary"]


def _doc(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _remind(path, to="REPO_READY", **over):
    res = learn.Result("t")
    learn.on_transition(str(path), {**_doc(path), **over}, to, res)
    assert all(f.severity != "BLOCK" for f in res.findings)          # a lesson never stops the work
    return ids(res)


def test_the_template_is_a_complete_lesson_and_bad_ones_are_named(job):
    path, _repo = job
    assert "LSN-002" in ids(learn.run("check", str(path)))                          # none yet
    for stage in learn.STAGES:
        _put(path, _lesson(stage=stage))
        assert learn.run("check", str(path)).status == "PASS"
    broken = _lesson(stage="built", risks=[])
    broken["decisions"][0]["chosen"] = "Something else"
    _put(path, broken)
    said = " ".join(f.message for f in learn.run("check", str(path)).findings)
    assert "risks" in said and "decision when" in said
    learn.lesson_path(path).write_text("title: [unclosed", encoding="utf-8")
    assert learn.run("check", str(path)).status == "FAIL"
    assert learn.view(path, _doc(path))["problem"]                                   # and the page still answers


def test_code_is_the_real_lines_before_and_after_and_stays_in_the_repository(job, tmp_path):
    path, repo = job
    doc = _doc(path)
    assert learn.snippet(doc, {"path": "src/guard.py", "lines": "1-2"}, before=True)["text"] == "old one\nold two"
    assert learn.snippet(doc, {"path": "src/guard.py", "lines": "3"})["text"] == "new three"
    (tmp_path / "secret.py").write_text("x", encoding="utf-8")
    for bad in ({"path": "../secret.py", "lines": "1"}, {"path": str(tmp_path / "secret.py"), "lines": "1"},
                {"path": "src/none.py", "lines": "1"}, {"path": "src/guard.py", "lines": "9"}, {"path": "src/guard.py"}):
        assert "problem" in learn.snippet(doc, bad) and "text" not in learn.snippet(doc, bad)
    # a credential merged into the working copy for a local run is never shown
    (repo / "app.properties").write_text("db.password=hunter2\n", encoding="utf-8")
    assert learn.snippet(doc, {"path": "app.properties", "lines": "1"})["text"] == "db.password="
    lesson = _lesson()
    lesson["example"]["after"][0]["code"] = {"path": "src/gone.py", "lines": "1"}
    _put(path, lesson)
    assert "LSN-003" in ids(learn.run("check", str(path)))


def test_reminders_come_when_the_plan_and_the_commit_are_near(job):
    path, _repo = job
    assert _remind(path) == {"LSN-001", "LSN-006"}
    assert _remind(path, adlc_version="1.8.0") == set()                              # an older task is left alone
    assert _remind(path, task_type="documentation") == set()
    assert _remind(path, current_state="IMPLEMENTATION") == set()
    assert learn.run("level", str(path), "new").status == "PASS"
    _put(path, _lesson())
    assert _remind(path) == set()
    assert _remind(path, "COMMIT_PR", current_state="QUALITY_GATE") == {"LSN-001"}   # a plan lesson is not the change
    _put(path, _lesson(stage="built"))
    assert _remind(path, "COMMIT_PR", current_state="QUALITY_GATE") == set()
    learn.lesson_path(path).unlink()
    learn.run("level", str(path), "off")
    assert _remind(path) == set()
    real = manifest.transition(str(path), "WAITING_FOR_USER")
    assert not any(i.startswith("LSN") for i in ids(real))


def test_a_question_goes_to_the_session_and_the_answer_comes_back(job):
    path, _repo = job
    assert _post(kind="ask", text="  ")[0] == 400
    assert _post(kind="ask", text="What is a hook?") == (200, "")
    assert "LSN-004" in _remind(path, current_state="IMPLEMENTATION")
    assert "LSN-004" in ids(manifest.transition(str(path), "REPO_READY"))
    assert "1 question(s) wait" in session.task_brief(path)
    assert learn.run("answer", str(path), question="q9", text="x").status == "FAIL"
    assert learn.run("answer", str(path), question="q1", text="A small program.").status == "PASS"
    assert learn.waiting(path) == [] and "Learn board" not in session.task_brief(path)
    shown = json.loads(ui.dispatch("GET", "/api/learn", {"id": ["learn-1"]}, None)[2])
    assert shown["learner"]["questions"][0]["answer"] == "A small program."


def test_a_working_session_hears_a_new_question_after_its_next_command(job, monkeypatch):
    """Asked in the middle of a state, a question waited for the next state move."""
    from adlc import hook, version
    path, _repo = job

    class Clean:
        findings, status = [], "PASS"
    monkeypatch.setattr("adlc.guard.post_shell", lambda m, cwd: Clean())
    monkeypatch.setattr(version, "rules_changed", lambda sid: False)
    monkeypatch.setattr(hook, "find_active_manifest", lambda cwd=None: path)
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    quiet = {"permission": "allow"}
    assert hook.handle("post", {}) == quiet                                    # nothing asked
    _post(id="learn-1", kind="ask", text="Why two files?")
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    assert hook.handle("post", {}) == quiet and not learn.waiting(path)[0].get("told_at")
    monkeypatch.delenv("ADLC_SUBAGENT")
    told = hook.handle("post", {})["additional_context"]
    assert 'q1 "Why two files?"' in told and "adlc learn answer" in told
    assert learn.waiting(path)[0]["told_at"]                                   # the page can say it was seen
    assert hook.handle("post", {}) == quiet                                    # once
    _post(id="learn-1", kind="ask", text="And who reads them?")
    again = hook.handle("post", {})["additional_context"]
    assert "And who reads them?" in again and "Why two files?" not in again
    monkeypatch.setattr(learn, "news", lambda m: 1 / 0)
    assert hook.handle("post", {}) == quiet                                    # never breaks the hook
    assert "learn-1" in learn.view(path, _doc(path))["ask"]


def test_an_older_task_gets_its_questions_answered_and_is_told_how_to_get_a_lesson(job):
    path, _repo = job
    old = {**_doc(path), "adlc_version": "1.7.0", "current_state": "DETERMINISTIC_VALIDATION"}
    path.write_text(json.dumps(old), encoding="utf-8")
    _post(kind="ask", text="Why two files?")
    assert _remind(path, "UNIT_INTEGRATION_TEST") == {"LSN-004"}                     # the question, and no lesson reminder
    shown = learn.view(path, old)
    assert shown["older"] and "stage built. I'm new to this module." in shown["request"]
    learn.set_level(old, "well")
    assert "stage plan. I know this module well." in learn.request_text({**old, "current_state": "DESIGN"})
    waiting = {**old, "current_state": "WAITING_FOR_USER", "resume_state": "QUALITY_GATE"}
    assert "stage built" in learn.request_text(waiting)
    assert learn.request_text({**old, "task_type": "review-round"}) == ""
    new = {**old, "adlc_version": "1.9.0"}
    assert learn.request_text({**new, "current_state": "DESIGN"}) == ""              # the agent is reminded by itself
    assert learn.request_text(new)                                                   # the plan passed without one


def test_the_page_keeps_answers_and_what_the_person_can_do(job):
    path, _repo = job
    before = path.read_bytes()
    _put(path, _lesson(stage="built"))
    assert _post(kind="level", text="some")[0] == 200 and _post(kind="level", text="expert")[0] == 400
    assert _post(kind="pick", key="when", text="Before the push")[0] == 200
    assert _post(kind="pick", key="nope", text="x")[0] == 400
    assert _post(kind="explain", text="The ticket comes first.")[0] == 200
    assert _post(kind="explain", text="x" * 5000)[0] == 400
    can = "Find the code behind a refusal"
    assert _post(kind="can", key=can, on=True)[0] == 200
    assert _post(kind="part", key="example")[0] == 200
    shown = json.loads(ui.dispatch("GET", "/api/learn", {"id": ["learn-1"]}, None)[2])
    assert shown["level"] == "some" and shown["learner"]["picks"] == {"when": "Before the push"}
    assert shown["knowledge"]["kernel"]["can"] == {can: "learn-1"}
    assert shown["lesson"]["example"]["before"][0]["code"]["text"] == "old one\nold two"
    said = " ".join(f.message for f in learn.run("show", str(path)).findings)
    assert "not the chosen 'Before the commit'" in said and "The ticket comes first." in said
    _post(kind="can", key=can, on=False)
    assert learn.knowledge()["kernel"]["can"] == {}
    assert path.read_bytes() == before                                               # the task itself is untouched
    assert ui.dispatch("GET", "/api/learn", {"id": ["../x"]}, None)[0] == 404


def test_every_state_and_task_type_is_known():
    wf = yaml.safe_load((CORE / "core" / "workflow.yaml").read_text(encoding="utf-8"))
    assert set(learn.STATES) == set(wf["states"]) | set(wf["special_states"])
    assert learn.TAUGHT <= {p.stem for p in (CORE / "core" / "workflows").glob("*.yaml")}
    assert set(learn.DUE) <= set(wf["states"])


def test_the_command_runs_as_typed(job, capsys):
    from adlc.__main__ import main
    path, _repo = job
    _put(path, _lesson())
    for args in (["check"], ["show"], ["level", "--level", "well"]):
        assert main(["learn", *args, "--manifest", str(path)]) == 0
    assert main(["learn", "level", "--manifest", str(path)]) != 0                    # no level given
    assert "Traceback" not in capsys.readouterr().out
    assert learn.level(_doc(path)) == "well"


def _helper(monkeypatch, tmp_path, stdout, code=0):
    """The helper with a stand-in for Claude Code. Returns what it was called with."""
    import subprocess as sp

    from adlc import tutor
    seen = {}

    def run(args, **kw):
        if args[0] != "claude-here":
            return real(args, **kw)
        seen.update(args=args, **kw)
        return sp.CompletedProcess(args, code, stdout, "it broke")
    real = sp.run
    monkeypatch.setattr(tutor, "command", lambda: "claude-here")
    monkeypatch.setattr(tutor.subprocess, "run", run)
    return seen


def _finish(started):
    for t in started:
        t.join(20)


@pytest.fixture
def threads(monkeypatch):
    from adlc import tutor
    made = []
    for name in ("start", "review"):
        real = getattr(tutor, name)
        monkeypatch.setattr(tutor, name, lambda *a, real=real: [made.append(t) for t in [real(*a)] if t] and None)
    return made


def test_the_page_answers_a_question_itself_and_the_helper_can_only_read(job, monkeypatch, tmp_path, threads):
    path, repo = job
    _put(path, _lesson())
    monkeypatch.setenv("CLAUDECODE", "1")
    seen = _helper(monkeypatch, tmp_path, json.dumps({"is_error": False, "result": "Because of A.\n\nSee guard.py:2."}))
    assert _post(id="learn-1", kind="ask", text="Why two files?") == (200, "")
    _finish(threads)
    q = learn.learner(path)["questions"][0]
    assert q["answer"].startswith("Because of A.") and q["by"] == "helper" and "helper_at" not in q
    args = seen["args"]
    assert "--restricted" in args and args[args.index("--tools") + 1] == "Read,Grep,Glob"
    assert args[args.index("--permission-mode") + 1] == "dontAsk" and "--strict-mcp-config" in args
    closed = args[args.index("--disallowedTools") + 1]
    assert all(f"Read(**/{x})" in closed for x in ("*.properties", "*.yaml", ".env*", "*.log", ".git/**"))
    assert Path(seen["cwd"]) == repo and "CLAUDECODE" not in seen["env"] and seen["env"]["ADLC"] == "off"
    assert "Why two files?" in seen["input"] and _lesson()["title"] in seen["input"]
    assert not any("Why two files?" in a for a in args)                 # the question is input, never an argument
    _post(id="learn-1", kind="ask", text="And then?")
    _finish(threads)
    assert "): Because of A." in seen["input"]                          # it knows what was asked before


def test_a_question_the_helper_cannot_answer_goes_to_the_session(job, monkeypatch, tmp_path, threads):
    from adlc import tutor
    path, _repo = job
    _helper(monkeypatch, tmp_path, "", code=1)
    _post(id="learn-1", kind="ask", text="Why?")
    _finish(threads)
    q = learn.learner(path)["questions"][0]
    assert not q.get("answer") and "it broke" in q["problem"] and "helper_at" not in q
    assert "Why?" in learn.news(path)                                   # the session gets it now
    _helper(monkeypatch, tmp_path, json.dumps({"result": "Because."}))
    assert _post(id="learn-1", kind="answer", key="q1") == (200, "")    # Try again
    _finish(threads)
    q = learn.learner(path)["questions"][0]
    assert q["answer"] == "Because." and "problem" not in q
    # an answer that is already there is kept
    assert tutor._update(path, "q1", answer="other") is None


def test_the_session_leaves_a_question_the_helper_is_on(job, monkeypatch):
    from adlc import tutor
    path, _repo = job
    _post(id="learn-1", kind="ask", text="Why?")                        # helper off in tests: it waits for the session
    assert learn.waiting(path) and learn.view(path, _doc(path))["helper"] is False
    tutor._update(path, "q1", helper_at=learn._now())
    assert not learn.waiting(path) and learn.news(path) == ""
    assert learn.view(path, _doc(path))["learner"]["questions"][0]["thinking"] is True
    tutor._update(path, "q1", helper_at="2026-01-01T00:00:00+00:00")    # the screen was closed half way
    assert learn.waiting(path)
    assert _post(id="learn-1", kind="answer", key="q1") == (200, "")    # without a helper it changes nothing
    monkeypatch.delenv("ADLC_LEARN_HELPER")
    monkeypatch.setattr(tutor.shutil, "which", lambda name: None)
    assert tutor.command() == ""


def test_the_persons_own_explanation_gets_feedback(job, monkeypatch, tmp_path, threads):
    """"There shouldn't be any feature change" was shown beside the model answer, and nothing said it missed the question."""
    path, _repo = job
    _put(path, _lesson(stage="built"))
    said = json.dumps({"right": "Nothing changes for callers.", "wrong": "", "missing": "What can go wrong.", "next": "What if a setting is missing?"})
    seen = _helper(monkeypatch, tmp_path, json.dumps({"result": "Here it is:\n" + said}))
    assert _post(id="learn-1", kind="explain", text="no feature change") == (200, "")
    _finish(threads)
    got = learn.view(path, _doc(path))["learner"]["review"]
    assert got["missing"] == "What can go wrong." and "wrong" not in got and not got["thinking"] and not got["stale"]
    assert _lesson()["explain"]["answer"][:30] in seen["input"] and "no feature change" in seen["input"]
    assert not any("no feature change" in a for a in seen["args"])
    _post(id="learn-1", kind="explain", text="a missing setting stops it")
    _finish(threads)
    assert "You asked them last time: What if a setting is missing?" in seen["input"]
    _helper(monkeypatch, tmp_path, "", code=1)
    _post(id="learn-1", kind="explain", text="third")
    _finish(threads)
    assert "it broke" in learn.view(path, _doc(path))["learner"]["review"]["problem"]
    _helper(monkeypatch, tmp_path, json.dumps({"result": "Good, but shorter."}))       # not the JSON asked for
    _post(id="learn-1", kind="explain", text="fourth")
    _finish(threads)
    assert learn.learner(path)["review"]["right"] == "Good, but shorter."
    monkeypatch.setattr("adlc.tutor.command", lambda: "")
    _post(id="learn-1", kind="explain", text="fifth")                   # feedback on an earlier text is not shown
    assert learn.view(path, _doc(path))["learner"]["review"] == {}


def test_an_answer_older_than_the_lesson_says_so(job, monkeypatch):
    import os
    import time
    path, _repo = job
    _put(path, _lesson())
    _post(id="learn-1", kind="ask", text="Is it tested?")
    learn.run("answer", str(path), question="q1", text="Not yet.")
    assert learn.view(path, _doc(path))["learner"]["questions"][0]["stale"] is False
    later = time.time() + 90
    os.utime(learn.lesson_path(path), (later, later))
    assert learn.view(path, _doc(path))["learner"]["questions"][0]["stale"] is True


def test_the_page_says_how_big_the_change_is(job, monkeypatch):
    """The lesson's few code examples made a change of 189 files look like three."""
    from adlc import whatchanged
    path, repo = job
    monkeypatch.setattr(whatchanged, "KEEP", 0)
    _git(repo, "mv", "app.properties", "settings.properties")
    for name in ("src/test/GuardTest.java", "helm/x/values.yaml", "README.md"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x\n", encoding="utf-8")
    row, = learn.view(path, _doc(path))["changes"]
    assert row["total"] == 5 and row["how"] == {"new": 3, "edited": 1, "moved": 1, "deleted": 0} and row["shared"] == []
    assert {k["name"]: k["files"] for k in row["kinds"]} == {
        "Program code": [["edited", "src/guard.py"]], "Tests of the code": [["new", "src/test/GuardTest.java"]],
        "Settings": [["moved", "settings.properties"]], "Installing on a server": [["new", "helm/x/values.yaml"]],
        "Documents": [["new", "README.md"]]}
    assert "svc: 5 files" in whatchanged.text(_doc(path)) and "moved settings.properties" in whatchanged.text(_doc(path))
    short = whatchanged.text(_doc(path), 200)              # the totals of every kind come before the names
    assert "the list is cut here" in short and "Documents: 1" in short and "new README.md" not in short
    other = path.parent.parent / "learn-2" / "task-manifest.json"
    other.parent.mkdir()
    other.write_text(json.dumps({**_doc(path), "task_id": "learn-2"}), encoding="utf-8")
    assert learn.view(path, _doc(path))["changes"][0]["shared"] == ["learn-2"]
    doc = _doc(path)
    doc["scope"]["repositories"][0].pop("baseline_commit")
    assert "did not record where it started" in learn.view(path, doc)["changes"][0]["problem"]
    doc["scope"]["repositories"][0]["role"] = "dependency"
    assert learn.view(path, doc)["changes"] == []


def test_the_page_says_when_the_work_last_moved(job):
    import os
    path, _repo = job
    doc = {**_doc(path), "state_history": [{"from": "A", "to": "IMPLEMENTATION_PLAN", "at": "2026-12-25T07:20:38Z"}]}
    os.utime(path, (1_766_000_000, 1_766_000_000))
    got = learn.view(path, doc)["progress"]
    assert got["since"] == "2026-12-25T07:20:38Z" and got["worked"].startswith("2025-12-17") and got["next"]
    assert learn.view(path, {**doc, "current_state": "NOT_A_STATE", "state_history": []})["progress"]["since"] == ""
