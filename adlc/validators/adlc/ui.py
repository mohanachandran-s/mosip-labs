"""Optional local screen for the same task the terminal uses.

  python -m adlc ui [--port 8765] [--learn]
  python -m adlc ui --review <pull request link>     a reviewer's page for one pull request (review_page.py)

Cursor and Claude stay the way you work. This command is the only thing that opens the screen.
Hooks and session start do not call it. The page lists tasks, shows what blocks the next move,
and records an approval or a transition through the existing commands. It listens on 127.0.0.1
only. A gate passes only when its check passes. The Learn tab shows the task's lesson and keeps the person's
answers and questions (learn.py); it never changes the task.

  UI-001  the page was served                                                     INFO
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import learn, manifest, records, task, tutor, workspace
from .result import BLOCK, Result

PAGE = Path(__file__).with_name("ui_page.html")
REVIEW_PAGE = Path(__file__).with_name("review_page.html")
BRAND = Path(__file__).with_name("ui_brand")
HOSTS = {"127.0.0.1", "localhost", "::1"}
_BRAND_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def _manifest(task_id: str) -> Path | None:
    if task_id in {".", ".."} or not task.ID_RX.fullmatch(task_id or ""):
        return None
    path = task.tasks_root() / task_id / "task-manifest.json"
    return path if path.is_file() else None


def _result(res: Result) -> dict:
    return json.loads(res.to_json())


def task_list() -> dict:
    active, _why = workspace.active_manifest()
    rows = []
    for tid, path, doc in task._iter():
        rows.append({
            "id": tid,
            "type": doc.get("task_type") or "",
            "state": doc.get("current_state") or "",
            "outcome": doc.get("outcome") or "",
            "active": active is not None and path.resolve() == active.resolve(),
        })
    return {"tasks": rows} if rows else {"tasks": [], "folder": os.getcwd(), "reads": str(task.tasks_root()),
                                        "command": open_command()}


def open_command() -> str:
    """The command that opens this screen for another project. The screen reads the folder it was started in: started
    elsewhere it said only "No task yet" while nine tasks were open in the project next door."""
    cli = (Path(__file__).resolve().parents[1] / "adlc_cli.py").as_posix()
    go, then = ("Set-Location", ";") if os.name == "nt" else ("cd", " &&")
    return f'{go} "<project folder>"{then} python "{cli}" ui --learn'


def _moves(doc: dict) -> tuple[list[str], str]:
    src = doc.get("current_state") or ""
    if src in ("WAITING_FOR_USER", "S_ESCALATE"):
        return ([doc["resume_state"]] if doc.get("resume_state") else []), ""
    try:
        ctx = manifest.Ctx(doc)
    except (OSError, ValueError, KeyError) as exc:
        return [], str(exc)
    try:
        return list(ctx.next_states(src)), ""
    except (KeyError, ValueError) as exc:
        return [], str(exc)


def task_view(task_id: str) -> dict | None:
    path = _manifest(task_id)
    if path is None:
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    moves, move_error = _moves(doc)
    nxt = task._next_state(doc) if not move_error else ""
    check = None
    if nxt:
        try:
            check = _result(manifest.transition(str(path), nxt))
        except (OSError, ValueError, KeyError) as exc:
            check = {"status": "NOT_RUN", "summary": str(exc), "findings": []}
    from . import brief
    return {
        "task_id": doc.get("task_id") or task_id,
        "task_type": doc.get("task_type") or "",
        "state": doc.get("current_state") or "",
        "outcome": doc.get("outcome") or "",
        "moves": moves,
        "next": nxt or "",
        "move_error": move_error,
        "facts": brief.facts(doc),
        "handoff": brief.handoff_text(str(path)),
        "actions": sorted(a for a in records.APPROVAL_ACTIONS if a != "standing"),
        "status": _result(records.status(str(path))),
        "check": check,
    }


def approve(body: dict) -> Result:
    path = _manifest(str(body.get("id") or ""))
    if path is None:
        return Result.not_run("ui", "unknown task")
    action = str(body.get("action") or "")
    exception = action == "gate_exception"
    gate = str(body.get("gate") or "") or None
    if exception and not gate:
        res = Result("ui")
        res.add("UI-002", BLOCK, "an exception names the gate")
        return res.finish()
    return records.approval_add(
        str(path), action, str(body.get("approver") or ""),
        str(body.get("reason") or ""), str(body.get("scope") or ""), gate, exception,
        str(body.get("follow_up") or "") or None)


def apply_move(body: dict) -> Result:
    path = _manifest(str(body.get("id") or ""))
    to_state = str(body.get("to") or "")
    if path is None or not to_state:
        return Result.not_run("ui", "pass a task and a state")
    return manifest.apply(str(path), to_state, str(body.get("note") or ""))


def learn_view(task_id: str) -> dict | None:
    path = _manifest(task_id)
    return None if path is None else learn.view(path, json.loads(path.read_text(encoding="utf-8")))


def learn_save(body: dict) -> str:
    path = _manifest(str(body.get("id") or ""))
    if path is None:
        return "unknown task"
    doc, kind = json.loads(path.read_text(encoding="utf-8")), body.get("kind")
    problem = "" if kind == "answer" else learn.save(path, doc, body)
    if not problem and kind in ("ask", "answer"):         # the person pressed Ask, or Answer now on a waiting question
        rows = learn.learner(path)["questions"]
        tutor.start(path, doc, str(body.get("key") or "") if kind == "answer" else rows[-1]["id"])
    if not problem and kind == "explain":
        tutor.review(path, doc)
    return problem


def _brand(path: str) -> tuple[str, bytes] | None:
    name = path.removeprefix("/brand/")
    if not name or "/" in name or "\\" in name or not task.ID_RX.match(name):
        return None
    file = (BRAND / name).resolve()
    if file.parent != BRAND.resolve() or not file.is_file():
        return None
    kind = _BRAND_TYPES.get(file.suffix.lower())
    if not kind:
        return None
    return kind, file.read_bytes()


def dispatch(method: str, path: str, query: dict, body: dict | None) -> tuple[int, str, bytes]:
    """One request. Returns status, content type, and body."""
    if method == "GET" and path.startswith("/brand/"):
        found = _brand(path)
        if found is None:
            return 404, "text/plain; charset=utf-8", b"not found"
        return 200, found[0], found[1]
    if method == "GET" and path in ("/", "/index.html"):
        try:
            page = PAGE.read_bytes()
        except OSError as exc:
            return 500, "text/plain; charset=utf-8", f"UI-001 {exc}".encode()
        return 200, "text/html; charset=utf-8", page
    if method == "GET" and path == "/api/tasks":
        return 200, "application/json", json.dumps(task_list()).encode()
    if method == "GET" and path == "/api/task":
        view = task_view((query.get("id") or [""])[0])
        if view is None:
            return 404, "application/json", b'{"status":"NOT_RUN","summary":"unknown task"}'
        return 200, "application/json", json.dumps(view).encode()
    if method == "GET" and path == "/api/learn":
        shown = learn_view((query.get("id") or [""])[0])
        if shown is None:
            return 404, "application/json", b'{"summary":"unknown task"}'
        return 200, "application/json", json.dumps(shown).encode()
    if method == "POST" and path == "/api/learn":
        problem = learn_save(body or {})
        return (400 if problem else 200), "application/json", json.dumps({"summary": problem}).encode()
    if method == "POST" and path == "/api/approve":
        res = approve(body or {})
        return (200 if res.status == "PASS" else 400), "application/json", res.to_json().encode()
    if method == "POST" and path == "/api/apply":
        res = apply_move(body or {})
        code = 200 if res.status == "PASS" else 400
        return code, "application/json", res.to_json().encode()
    return 404, "text/plain; charset=utf-8", b"not found"


class Handler(BaseHTTPRequestHandler):
    route = staticmethod(dispatch)

    def _send(self, code: int, content_type: str, payload: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _refuse(self, code: int, text: str) -> bool:
        self._send(code, "text/plain; charset=utf-8", text.encode())
        return False

    def _local(self, post: bool) -> bool:
        host = (self.headers.get("Host") or "").strip()
        name = host.split(":")[0].strip("[]")
        if name not in HOSTS:
            return self._refuse(403, "forbidden")
        expected = getattr(self.server, "ui_origin", "")
        if expected and host != urlparse(expected).netloc:
            return self._refuse(403, "forbidden")
        if not post:
            return True
        origin = (self.headers.get("Origin") or "").rstrip("/")
        want = (expected or f"http://{host}").rstrip("/")
        if origin != want:
            return self._refuse(403, "forbidden")
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._refuse(415, "unsupported media type")
        return True

    def do_GET(self) -> None:  # noqa: N802
        if not self._local(False):
            return
        parsed = urlparse(self.path)
        code, kind, payload = self.route("GET", parsed.path, parse_qs(parsed.query), None)
        self._send(code, kind, payload)

    def do_POST(self) -> None:  # noqa: N802
        if not self._local(True):
            return
        parsed = urlparse(self.path)
        code, kind, payload = self.route("POST", parsed.path, parse_qs(parsed.query), self._body())
        self._send(code, kind, payload)

    def log_message(self, fmt: str, *args) -> None:
        return


def serve(port: int = 8765, host: str = "127.0.0.1", open_browser: bool = True, learn: bool = False,
          review: str = "") -> int:
    if host not in HOSTS:
        print("the UI listens on this machine only")
        return 2
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"             # the page asks Git often: it must not lock out a session's commit
    handler = Handler
    if review:
        import subprocess
        from . import review_page
        try:
            route = review_page.routes(review_page.Review(review), REVIEW_PAGE)
        except (review_page.Problem, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            print(exc)
            return 2
        handler = type("ReviewHandler", (Handler,), {"route": staticmethod(route)})
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{server.server_address[1]}/"
    server.ui_origin = url
    if learn:
        url += "#learn"
    print(f"ADLC UI {url}  (Ctrl+C to stop)", flush=True)
    if not review and not any(True for _ in task._iter()):
        print(f"no tasks here: this screen reads {task.tasks_root()}\nfor another project, stop it and run: "
              f"{open_command()}", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0
