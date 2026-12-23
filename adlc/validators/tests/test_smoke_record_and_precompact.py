"""B219: MAN-024 reads the status codes an `adlc run` smoke asserted. B220: the hand-over before a compact is quick."""
from __future__ import annotations

import json

from test_sdlc import doc, write

from adlc import handover, manifest


def _rec(tmp_path, name, **kw):
    p = tmp_path / name
    p.write_text(json.dumps({"command": "bash smoke.sh", "exit_code": 0, **kw}), encoding="utf-8")
    return p


def test_a_passing_smoke_that_names_its_codes_proves_401_403(tmp_path):
    assert manifest._smoke_proves(_rec(tmp_path, "smoke.json", expects=["401", "403"]))
    assert manifest._smoke_proves(_rec(tmp_path, "smoke-b.json", command="bash smoke.sh 401:/a 403:/b"))


def test_a_smoke_that_failed_or_names_no_code_does_not(tmp_path):
    assert not manifest._smoke_proves(_rec(tmp_path, "smoke.json", expects=["401"], exit_code=1))     # failed
    assert not manifest._smoke_proves(_rec(tmp_path, "smoke-b.json"))                                 # asserts nothing
    assert not manifest._smoke_proves(_rec(tmp_path, "smoke-c.json", expects=["200"]))               # no role check
    assert not manifest._smoke_proves(_rec(tmp_path, "smoke-d.json", expects=["403"], role="baseline"))


def test_the_hand_over_before_a_compact_skips_the_slow_check(tmp_path, monkeypatch):
    m = write(tmp_path, doc(task_id="T", current_state="IMPLEMENTATION"))
    def slow(*_a, **_k):
        raise AssertionError("the transition check ran before a compact")
    monkeypatch.setattr(manifest, "transition", slow)
    text = handover.build(tmp_path / "task-manifest.json" if not isinstance(m, str) else __import__("pathlib").Path(m),
                          json.loads(open(m, encoding="utf-8").read()), quick=True)
    assert "was not checked before the compact" in text
