"""GRD-020: a task session does not change Crewline, the rules it is gated by. The session that works in the Crewline
checkout (no task of its own there) still edits it."""
from __future__ import annotations

import json

from crewline import guard

ROOT = guard.crewline_roots()[0]


def _manifest(tmp_path):
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps({"task_id": "T-1", "state": "IMPLEMENTATION",
                             "scope": {"approved_paths": ["src/**"]}}), encoding="utf-8")
    return str(m)


def _rules(res):
    return {f.rule_id for f in res.findings}


def test_write_into_crewline_from_a_task_session_blocks(tmp_path):
    m = _manifest(tmp_path)
    target = str(ROOT / "validators" / "crewline" / "diff_coverage.py")
    assert "GRD-020" in _rules(guard.check_write(target, m, cwd=str(tmp_path)))
    # working in the Crewline checkout itself, or with no task, is not a task session for it
    assert "GRD-020" not in _rules(guard.check_write(target, m, cwd=str(ROOT)))
    assert "GRD-020" not in _rules(guard.check_write(target, None, cwd=str(tmp_path)))


def test_shell_writes_into_crewline_block_and_reads_do_not(tmp_path):
    m = _manifest(tmp_path)
    r = ROOT.as_posix()
    bash = f"/{r[0].lower()}{r[2:]}" if r[1] == ":" else r
    for cmd in (f"echo x > {r}/core/tools.yaml",
                f"sed -i 's/a/b/' {bash}/validators/crewline/guard.py",
                f"cp fix.py {bash}/validators/crewline/guard.py",
                f"cat x | tee -a {r}/README.md"):
        assert "GRD-020" in _rules(guard.check_shell(cmd, m)), cmd
    for cmd in (f"grep -n DCV {bash}/validators/crewline/diff_coverage.py",
                f"python {r}/validators/x.py > out.txt",
                f"sed -n 1,5p {bash}/core/tools.yaml"):
        assert "GRD-020" not in _rules(guard.check_shell(cmd, m)), cmd
    assert "GRD-020" not in _rules(guard.check_shell(f"echo x > {r}/core/tools.yaml", None))
