"""I159: a deterministic_validation exception recorded `--for-repo` (scope: the repository paths it is about, with a
follow-up) covers a later task in the same task folder that changes nothing under those paths. SYNCDATA-INTO-ADMIN and
ARCH-REVIEW-FIXES asked the same api-test coverage-matrix exception word for word."""
from __future__ import annotations

import json
import subprocess

from adlc import records, task
from adlc.exceptions import repo_standing


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _setup(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    repo = tmp_path / "repo"
    (repo / "api-test").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "api-test/case.yml").write_text("a: 1\n", encoding="utf-8")
    (repo / "src/App.java").write_text("class App {}\n", encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "base"]):
        _git(repo, *args)
    base = _git(repo, "rev-parse", "HEAD")
    tasks = tmp_path / "tasks"
    first, later = tasks / "FIRST" / "task-manifest.json", tasks / "LATER" / "task-manifest.json"
    for m, tid in ((first, "FIRST"), (later, "LATER")):
        m.parent.mkdir(parents=True)
        doc = task.skeleton(tid, "refactor")
        doc.setdefault("scope", {})["base_commit"] = base
        doc["scope"]["repositories"] = [{"name": "repo", "path": str(repo)}]
        m.write_text(json.dumps(doc), encoding="utf-8")
    return repo, tasks, first, later


def _record(first, **kw):
    return records.approval_add(str(first), "", "mohan", "api-test has no coverage matrix", kw.get("scope", "api-test"),
                                "deterministic_validation", True, kw.get("follow_up", "apitest-admin-merge"),
                                for_repo=True)


def test_covers_a_later_task_that_leaves_the_paths_alone(tmp_path, monkeypatch):
    repo, tasks, first, later = _setup(tmp_path, monkeypatch)
    assert _record(first).status == "PASS"
    (repo / "src/App.java").write_text("class App { int x; }\n", encoding="utf-8")
    doc = json.loads(later.read_text(encoding="utf-8"))
    got = repo_standing(doc, "deterministic_validation", tasks)
    assert got and got["from_task"] == "FIRST" and got["follow_up"] == "apitest-admin-merge"
    assert repo_standing(doc, "full_regression", tasks) is None          # only the gates it is meant for


def test_a_task_that_changes_those_paths_is_asked_again(tmp_path, monkeypatch):
    repo, tasks, first, later = _setup(tmp_path, monkeypatch)
    assert _record(first).status == "PASS"
    (repo / "api-test/case.yml").write_text("a: 2\n", encoding="utf-8")
    assert repo_standing(json.loads(later.read_text(encoding="utf-8")), "deterministic_validation", tasks) is None


def test_needs_paths_and_follow_up_and_a_plain_exception_does_not_carry(tmp_path, monkeypatch):
    repo, tasks, first, later = _setup(tmp_path, monkeypatch)
    assert _record(first, follow_up="").status == "FAIL"
    assert _record(first, scope="the api test project").status == "FAIL"
    assert records.approval_add(str(first), "", "mohan", "no matrix", "api-test", "deterministic_validation", True,
                                "apitest-admin-merge").status == "PASS"
    assert repo_standing(json.loads(later.read_text(encoding="utf-8")), "deterministic_validation", tasks) is None


def test_editing_the_record_after_it_was_written_voids_it(tmp_path, monkeypatch):
    repo, tasks, first, later = _setup(tmp_path, monkeypatch)
    assert _record(first).status == "PASS"
    doc = json.loads(first.read_text(encoding="utf-8"))
    doc["exceptions"][-1]["scope"] = "api-test,src"
    first.write_text(json.dumps(doc), encoding="utf-8")
    assert repo_standing(json.loads(later.read_text(encoding="utf-8")), "deterministic_validation", tasks) is None
