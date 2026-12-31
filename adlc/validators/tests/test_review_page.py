"""1.9.0: a reviewer opens a pull request as a page. The author's task puts the story in the description; the page
reads it back, counts the files from the code, and answers questions about both versions."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from adlc import learn, pr_story, review_page, tutor, ui

CORE = Path(__file__).resolve().parents[2]
LINK = "https://github.com/acme/svc/pull/7"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@e.x", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def ids(res):
    return {f.rule_id for f in res.findings}


@pytest.fixture
def job(tmp_path, monkeypatch):
    """(manifest, repo, base, head): a finished task whose repository stands in for GitHub."""
    monkeypatch.setenv("ADLC_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path / "tasks"))
    repo = tmp_path / "svc"
    (repo / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(repo))
    (repo / "src" / "guard.py").write_text("old one\nold two\n", encoding="utf-8")
    (repo / "src" / "same.py").write_text("".join(f"line {n}\n" for n in range(20)), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "lib").mkdir()
    _git(repo, "mv", "src/same.py", "lib/same.py")
    (repo / "src" / "guard.py").write_text("new one\nnew two\nnew three\n", encoding="utf-8")
    (repo / "src" / "extra.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    head = _git(repo, "rev-parse", "HEAD")
    lesson = yaml.safe_load((CORE / "templates" / "lesson.yaml").read_text(encoding="utf-8"))
    lesson["stage"] = "built"
    lesson["example"]["before"][0]["code"] = {"path": "src/guard.py", "lines": "1-2"}
    lesson["example"]["after"][0]["code"] = {"path": "src/guard.py", "lines": "3", "repo": "svc"}
    path = tmp_path / "tasks" / "rev-1" / "task-manifest.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "task_id": "rev-1", "task_type": "feature", "current_state": "COMMIT_PR",
        "scope": {"module": "svc", "repositories": [{"name": "svc", "path": str(repo), "baseline_commit": base}]},
        "gates": [{"gate": "build", "status": "PASS"}, {"gate": "system_tests", "status": "FAIL"},
                  {"gate": "component_tests", "status": "NOT_APPLICABLE", "rationale": r"see D:\work\x"},
                  {"gate": "token_budget", "status": "FAIL"}],
        "approvals": [{"action": "gate_exception", "gate": "system_tests", "reason": "no test server this week"}]}),
        encoding="utf-8")
    learn.lesson_path(path).parent.mkdir()
    learn.lesson_path(path).write_text(yaml.safe_dump(lesson), encoding="utf-8")
    (path.parent / "learn" / "learner.json").write_text(
        json.dumps({"explain": "MY PRIVATE WORDS", "questions": [{"id": "q1", "text": "MY PRIVATE QUESTION"}]}), encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{repo.as_posix()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/acme/svc.git")
    monkeypatch.setattr(tutor, "command", lambda: "")
    return path, repo, base, head


def _open(monkeypatch, base, head, body=""):
    pr = {"title": "T", "author": {"login": "ann"}, "state": "OPEN", "baseRefName": "develop", "headRefOid": head,
          "body": body, "statusCheckRollup": [{"name": "DCO", "status": "COMPLETED", "conclusion": "FAILURE"}]}
    monkeypatch.setattr(review_page, "_pull", lambda *a: (pr, base))
    return review_page.Review(LINK, say=lambda _t: None)


def _section(path):
    assert pr_story.run(str(path)).status == "PASS"
    return (path.parent / "packets" / "pr-story.md").read_text(encoding="utf-8")


def test_the_story_goes_out_and_comes_back(job):
    path, _repo, _base, head = job
    text = _section(path)
    assert "PRIVATE" not in text                          # the person's own answers never leave
    data, problem = pr_story.read("Intro\r\n\r\n" + text.replace("\n", "\r\n") + "\r\nmore")
    assert problem == "" and data["commit"] == head and data["decisions"][0]["chosen"] == "Before the commit"
    proof = {p["check"]: p for p in data["proof"]}
    assert proof["The code builds"]["result"] == "passed"
    outside = proof["Tests from outside against the running program"]
    assert outside["result"] == "accepted without it" and outside["note"] == "no test server this week"
    assert "note" not in proof["Tests of one part with its real neighbours"]    # its reason holds a local path
    assert len(proof) == 3                                # the token budget says nothing to a reviewer


def test_the_story_says_what_a_reviewer_will_miss(job):
    path = job[0]
    lesson = learn.load(path)[0]
    del lesson["review"]["not_tested"]
    learn.lesson_path(path).write_text(yaml.safe_dump(lesson), encoding="utf-8")
    res = pr_story.run(str(path))
    assert res.status == "PASS" and [f.message for f in res.findings if f.rule_id == "STY-002"] == \
        ["the lesson has no review.not_tested: what was not tested"]
    learn.lesson_path(path).unlink()
    assert {"STY-001", "STY-002"} <= ids(pr_story.run(str(path)))


@pytest.mark.parametrize("bad", [r"Run it from D:\Mohan\work", "look in /home/ann/x", "db password=Tr0ub4dor99"])
def test_the_story_refuses_a_secret_or_a_local_path(job, bad):
    path = job[0]
    lesson = learn.load(path)[0]
    lesson["debug"] = bad
    learn.lesson_path(path).write_text(yaml.safe_dump(lesson), encoding="utf-8")
    res = pr_story.run(str(path))
    assert "STY-003" in ids(res) and res.status != "PASS" and not (path.parent / "packets" / "pr-story.md").exists()
    assert "Tr0ub4dor99" not in res.to_json()


def test_a_description_someone_else_wrote_cannot_harm_the_page():
    def wrap(text):
        return f"{pr_story.START}\n````yaml\n{text}\n````\n{pr_story.END}"
    assert pr_story.read("no story") == (None, "")
    assert pr_story.read(pr_story.START + " cut")[1]
    assert pr_story.read(wrap("a: &a [x, x]\nb: [*a, *a]"))[1]
    assert pr_story.read(wrap("a: [")) [1] and pr_story.read(wrap("- list"))[1]
    assert pr_story.read(wrap("a: !!python/object/apply:os.system [x]"))[1]
    shown = review_page._shown({"decisions": "x", "proof": [1, {"check": ["a"]}], "risks": {"a": 1}, "example": 3}, {})
    assert shown["decisions"] == [] and shown["risks"] == [] and shown["proof"][0]["result"] == ""


def test_the_page_shows_the_change(job, monkeypatch):
    path, repo, base, head = job
    before = _git(repo, "status", "--porcelain")
    review = _open(monkeypatch, base, head, _section(path))
    view = review.view()
    assert view["total"] == 3 and view["how"] == {"new": 1, "edited": 1, "moved and edited": 0, "moved": 1, "deleted": 0}
    assert view["first"]["by"] == "author" and view["first"]["rows"][0]["how"] == "edited"
    assert view["checks"]["failed"] == ["DCO"] and not view["older"]
    steps = view["story"]["example"]
    assert steps["before"][0]["code"]["text"] == "old one\nold two" and steps["after"][0]["code"]["text"] == "new three"
    assert (review.folder / "before" / "src" / "same.py").is_file() and (review.folder / "code" / "lib" / "same.py").is_file()
    assert _git(repo, "status", "--porcelain") == before
    assert "moved lib/same.py (from src/same.py)" in review.files_text()


def test_no_story_and_new_commits(job, monkeypatch):
    path, repo, base, head = job
    review = _open(monkeypatch, base, head)
    view = review.view()
    assert view["story"] is None and view["first"]["by"] == "size"
    assert [r["path"] for r in view["first"]["rows"]] == ["src/guard.py", "src/extra.py"]     # the moved file is not work
    text = _section(path)
    review.save({"kind": "ask", "text": "Is it safe?"})
    (repo / "src" / "extra.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "more")
    learn_file = review.folder / "learn" / "learner.json"
    data = json.loads(learn_file.read_text(encoding="utf-8"))
    data["questions"][0]["answer"] = "yes"
    learn_file.write_text(json.dumps(data), encoding="utf-8")
    assert not review.view()["questions"][0]["stale"]
    new = _git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(review_page, "_pull", lambda *a: ({"headRefOid": new, "body": text}, base))
    assert review.save({"kind": "refresh"}) == ""
    view = review.view()
    assert view["older"] and view["questions"][0]["stale"] and view["pr"]["commit"] == new
    assert (review.folder / "code" / "src" / "extra.py").read_text(encoding="utf-8") == "x = 2\n"


def test_a_question_reads_both_versions_and_nothing_else(job, monkeypatch):
    path, _repo, base, head = job
    review = _open(monkeypatch, base, head, _section(path))
    seen = {}
    monkeypatch.setattr(tutor, "command", lambda: "claude")
    monkeypatch.setattr(tutor, "ask", lambda claude, folder, text, closed: seen.update(folder=folder, text=text, closed=closed)
                        or ("src/guard.py:3 does it.", ""))
    started = []
    real = tutor.start
    monkeypatch.setattr(tutor, "start", lambda *a: started.append(real(*a)))
    assert review.save({"kind": "ask", "text": "Who checks it?"}) == ""
    started[0].join(10)
    assert review.view()["questions"][0]["answer"] == "src/guard.py:3 does it."
    assert seen["folder"] == review.folder and "Who checks it?" in seen["text"] and "Ask the author:" in seen["text"]
    assert "edited src/guard.py" in seen["text"] and "key" in seen["closed"] and "PRIVATE" not in seen["text"]
    assert "Read(**/*.pem)" in ",".join(tutor.arguments("claude", seen["closed"]))
    assert review.save({"kind": "level", "text": "off"})


@pytest.mark.parametrize("link", ["", "7", "http://github.com/a/b/pull/7", "https://github.com.evil.io/a/b/pull/7",
                                  "https://github.com/../b/pull/7", "https://github.com/a/--upload-pack/pull/7",
                                  "https://github.com/a/b/issues/7"])
def test_only_a_pull_request_link_is_read(link, monkeypatch):
    monkeypatch.setattr(review_page.Review, "load", lambda self: pytest.fail("it was read"))
    with pytest.raises(review_page.Problem):
        review_page.Review(link)


def test_the_review_server_has_no_task_routes(job, monkeypatch):
    _path, _repo, base, head = job
    route = review_page.routes(_open(monkeypatch, base, head), ui.REVIEW_PAGE)
    assert route("GET", "/", {}, None)[0] == 200 and b"/api/review" in route("GET", "/", {}, None)[2]
    assert json.loads(route("GET", "/api/review", {}, None)[2])["total"] == 3
    assert route("POST", "/api/review", {}, {"kind": "nonsense"})[0] == 400
    for path in ("/api/approve", "/api/apply", "/api/tasks", "/api/learn"):
        assert route("POST", path, {}, {})[0] == 404 and route("GET", path, {}, None)[0] == 404


def test_a_problem_is_said_plainly(monkeypatch, capsys):
    monkeypatch.setattr(review_page.shutil, "which", lambda name: None)
    assert ui.serve(0, open_browser=False, review=LINK) == 2
    assert "gh auth login" in capsys.readouterr().out
