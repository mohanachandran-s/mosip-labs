"""B169: `adlc mocks` read every path containing "mock", including the task folder, so its own evidence (mocks.json,
mocks-pre.stdout) came back as 3 mappings without a source. The task folder, git internals and installed packages are
skipped; a real uncited mapping in the repository still blocks."""
from __future__ import annotations

from pathlib import Path

from adlc.capabilities import mocks

UNCITED = '{"request": {"method": "GET", "url": "/v1/x"}, "response": {"status": 200}}'


def _put(root: Path, rel: str, text: str = UNCITED) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_own_evidence_and_tool_folders_are_not_mocks(tmp_path):
    for rel in (".adlc-work/tasks/T-1/evidence/mocks.json", ".adlc-work/tasks/T-1/evidence/mocks-pre.stdout",
                ".crewline-work/tasks/T-0/evidence/mocks.json", ".git/mock-hook", "node_modules/mockjs/a.json"):
        _put(tmp_path, rel)
    _put(tmp_path, "local-dev-setup/wiremock/mappings/x.json",
         '{"request": {"url": "/v1/x"}, "response": {}, "metadata": {"note": "source: svc/XController.java:42"}}')
    res = mocks(str(tmp_path))
    assert res.status == "PASS", res.to_text()


def test_an_uncited_mapping_in_the_repository_still_blocks(tmp_path):
    _put(tmp_path, ".adlc-work/tasks/T-1/evidence/mocks.json")
    _put(tmp_path, "local-dev-setup/wiremock/mappings/partner.json")
    res = mocks(str(tmp_path))
    assert res.status == "FAIL"
    assert [f.message for f in res.findings if f.severity == "BLOCK"] == \
        ["partner.json mapping has no source: file:line or URL"]
