"""The local screen uses the same task folder and the same approval and transition commands."""
from __future__ import annotations

import json
import threading
from urllib.request import urlopen

from adlc import records, task, ui


def _task(tmp_path, monkeypatch) -> dict:
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path))
    monkeypatch.delenv("ADLC_TASK_MANIFEST", raising=False)
    doc = task.skeleton("ui-1", "feature")
    doc["current_state"] = "IMPLEMENTATION"
    folder = tmp_path / "ui-1"
    folder.mkdir()
    (folder / "task-manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_the_page_lists_a_task_and_shows_the_block(tmp_path, monkeypatch):
    _task(tmp_path, monkeypatch)
    code, kind, page = ui.dispatch("GET", "/", {}, None)
    assert code == 200 and kind.startswith("text/html") and b"Check and apply" in page
    assert b"/brand/mosip-lockup.png" in page and b"Optional." in page and b"Follow-up" in page
    logo = ui.dispatch("GET", "/brand/mosip-lockup.png", {}, None)
    assert logo[0] == 200 and logo[1] == "image/png" and logo[2][:8] == b"\x89PNG\r\n\x1a\n"
    assert ui.dispatch("GET", "/brand/../ui.py", {}, None)[0] == 404
    listed = json.loads(ui.dispatch("GET", "/api/tasks", {}, None)[2])
    assert listed["tasks"][0]["id"] == "ui-1"
    view = json.loads(ui.dispatch("GET", "/api/task", {"id": ["ui-1"]}, None)[2])
    assert view["state"] == "IMPLEMENTATION"
    assert "standing" not in view["actions"]
    assert ui.dispatch("GET", "/api/task", {"id": ["."]}, None)[0] == 404
    assert ui.dispatch("GET", "/api/task", {"id": [".."]}, None)[0] == 404
    assert view["check"]["status"] == "FAIL"
    assert "HND-001" in [f["rule_id"] for f in view["check"]["findings"]]
    missing = ui.dispatch("GET", "/api/task", {"id": ["../ui-1"]}, None)
    assert missing[0] == 404


def test_a_screen_with_no_tasks_says_where_it_looks_and_how_to_open_another_project(tmp_path, monkeypatch, capsys):
    """Started outside the project, the page said only "No task yet" while nine tasks were open next door."""
    monkeypatch.setenv("ADLC_TASKS", str(tmp_path / "none"))
    monkeypatch.chdir(tmp_path)
    listed = json.loads(ui.dispatch("GET", "/api/tasks", {}, None)[2])
    assert listed["tasks"] == [] and listed["folder"] == str(tmp_path) and listed["reads"] == str(tmp_path / "none")
    assert "<project folder>" in listed["command"] and "adlc_cli.py" in listed["command"]
    page = ui.PAGE.read_text(encoding="utf-8")
    assert all(f'id="empty-{key}"' in page for key in ("folder", "command", "reads"))
    monkeypatch.setattr(ui.ThreadingHTTPServer, "serve_forever", lambda self: None)
    ui.serve(port=0, open_browser=False)
    assert "no tasks here" in capsys.readouterr().out
    _task(tmp_path, monkeypatch)
    assert set(json.loads(ui.dispatch("GET", "/api/tasks", {}, None)[2])) == {"tasks"}
    ui.serve(port=0, open_browser=False)
    assert "no tasks here" not in capsys.readouterr().out


def test_an_approval_is_the_persons_and_a_failed_check_does_not_move(tmp_path, monkeypatch):
    _task(tmp_path, monkeypatch)
    agent = ui.approve({
        "id": "ui-1", "approver": "orchestrator", "action": "design",
        "reason": "the screen is the second door", "scope": "panel",
    })
    assert "MAN-010" in [f.rule_id for f in agent.findings]
    ok = ui.approve({
        "id": "ui-1", "approver": "Siva", "action": "design",
        "reason": "the screen is the second door", "scope": "panel",
    })
    assert ok.status == "PASS"
    saved = json.loads((tmp_path / "ui-1" / "task-manifest.json").read_text(encoding="utf-8"))
    assert saved["approvals"][-1]["approver"] == "Siva"
    assert saved["approvals"][-1]["action"] == "design"
    view = ui.task_view("ui-1")
    moved = ui.apply_move({"id": "ui-1", "to": view["next"], "note": ""})
    assert moved.status == "FAIL"
    stayed = json.loads((tmp_path / "ui-1" / "task-manifest.json").read_text(encoding="utf-8"))
    assert stayed["current_state"] == "IMPLEMENTATION"
    assert ui.serve(port=1, host="0.0.0.0") == 2
    assert records.APPROVAL_ACTIONS  # the page offers these, not a private set


def test_the_server_answers_on_this_machine(tmp_path, monkeypatch):
    _task(tmp_path, monkeypatch)
    server = ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        with urlopen(f"http://127.0.0.1:{port}/api/tasks") as reply:
            body = json.loads(reply.read().decode())
        assert body["tasks"][0]["state"] == "IMPLEMENTATION"
    finally:
        server.shutdown()
        server.server_close()
