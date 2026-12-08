"""B161: `status` takes --id / --manifest / a path and does not call an open task closed. I76: plan_readiness names
its producer in `--next`."""
from __future__ import annotations

import subprocess
import sys

from test_sdlc import doc, write

from crewline import manifest, records


def test_status_on_a_manifest_path_is_the_full_report(tmp_path):
    m = write(tmp_path, doc())
    out = subprocess.run([sys.executable, "-m", "crewline", "status", str(m)], capture_output=True, text=True)
    assert "closed, no active task" not in out.stdout
    out = subprocess.run([sys.executable, "-m", "crewline", "status", "--manifest", str(m)], capture_output=True,
                         text=True)
    assert "unrecognized arguments" not in out.stderr


def test_open_newest_task_is_not_closed(tmp_path):
    m = write(tmp_path, doc())
    res = records.status(m, closed=True)
    assert any(f.rule_id == "STS-003" for f in res.findings)
    assert not any("closed, no active task" in f.message for f in res.findings)


def test_plan_readiness_has_a_producer():
    assert "software-developer" in manifest._producer({"gate": "plan_readiness", "eq": "PASS"})
