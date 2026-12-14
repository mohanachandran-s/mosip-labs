"""GRD-020: a task session does not change ADLC Framework, the rules it is gated by. The session that works in the ADLC Framework
checkout (no task of its own there) still edits it."""
from __future__ import annotations

import json

from adlc import guard

ROOT = guard.adlc_roots()[0]


def _manifest(tmp_path):
    m = tmp_path / "task-manifest.json"
    m.write_text(json.dumps({"task_id": "T-1", "state": "IMPLEMENTATION",
                             "scope": {"approved_paths": ["src/**"]}}), encoding="utf-8")
    return str(m)


def _rules(res):
    return {f.rule_id for f in res.findings}


def test_write_into_adlc_from_a_task_session_blocks(tmp_path):
    m = _manifest(tmp_path)
    target = str(ROOT / "validators" / "adlc" / "diff_coverage.py")
    assert "GRD-020" in _rules(guard.check_write(target, m, cwd=str(tmp_path)))
    # working in the ADLC Framework checkout itself, or with no task, is not a task session for it
    assert "GRD-020" not in _rules(guard.check_write(target, m, cwd=str(ROOT)))
    assert "GRD-020" not in _rules(guard.check_write(target, None, cwd=str(tmp_path)))


def test_shell_writes_into_adlc_block_and_reads_do_not(tmp_path):
    m = _manifest(tmp_path)
    r = ROOT.as_posix()
    bash = f"/{r[0].lower()}{r[2:]}" if r[1] == ":" else r
    for cmd in (f"echo x > {r}/core/tools.yaml",
                f"sed -i 's/a/b/' {bash}/validators/adlc/guard.py",
                f"cp fix.py {bash}/validators/adlc/guard.py",
                f"cat x | tee -a {r}/README.md"):
        assert "GRD-020" in _rules(guard.check_shell(cmd, m)), cmd
    for cmd in (f"grep -n DCV {bash}/validators/adlc/diff_coverage.py",
                f"python {r}/validators/x.py > out.txt",
                f"sed -n 1,5p {bash}/core/tools.yaml"):
        assert "GRD-020" not in _rules(guard.check_shell(cmd, m)), cmd
    assert "GRD-020" not in _rules(guard.check_shell(f"echo x > {r}/core/tools.yaml", None))


def test_scripts_and_git_changes_into_adlc_block(tmp_path):
    """B183: PMS-INTO-ADMIN changed ADLC through a Python script and a new branch there; only a direct Edit was caught."""
    m = _manifest(tmp_path)
    r = ROOT.as_posix()
    bash = f"/{r[0].lower()}{r[2:]}" if r[1] == ":" else r
    script = tmp_path / "fix_beans.py"
    script.write_text(f"p = '{r}/validators/adlc/capabilities.py'\ns = open(p).read()\nopen(p, 'w').write(s)\n",
                      encoding="utf-8")
    for cmd in (f"python {script}",
                f"python - <<'EOF'\nopen('{r}/validators/adlc/beans.py', 'w').write('x')\nEOF",
                f"cd {bash} && git checkout -b fix/beans-decision",
                f"git -C {bash} commit -s -m 'beans takes --decision'",
                f"cd {bash}/validators && git apply /tmp/fix.patch"):
        assert "GRD-020" in _rules(guard.check_shell(cmd, m)), cmd


def test_running_and_reading_adlc_while_working_elsewhere_is_not_a_write(tmp_path):
    m = _manifest(tmp_path)
    r = ROOT.as_posix()
    bash = f"/{r[0].lower()}{r[2:]}" if r[1] == ":" else r
    for cmd in (f"{bash}/bin/adlc gates refresh --id T && git commit -s -m 'merge PMS'",
                f"cd {bash}/validators && python -m adlc observe abc --no-mark",
                f"git -C {bash} log --oneline -3",
                f"cd {bash} && git status --short && cd /d/work && git commit -s -m x",
                f"python - <<'EOF'\nimport json; json.load(open('{r}/core/usage-budget.yaml'))\nEOF"):
        assert "GRD-020" not in _rules(guard.check_shell(cmd, m)), cmd
