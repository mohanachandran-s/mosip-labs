"""Cursor without an ADLC Framework clone: the module's .cursor/adlc.py bootstrap (templates/module-cursor/)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]                 # .../adlc
TPL = ROOT / "templates" / "module-cursor"
FAKE_CLI = ("import json, sys\n"
            "print(json.dumps({'args': sys.argv[1:], 'stdin': sys.stdin.read(), 'v': VERSION}))\n")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout


def commit(cwd, msg):
    git(cwd, "add", "-A")
    git(cwd, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", msg)


def source_repo(tmp_path, version="1"):
    """A stand-in for mosip-labs: adlc/validators/adlc_cli.py echoes what it was given."""
    src = tmp_path / "labs"
    (src / "adlc/validators").mkdir(parents=True)
    (src / "adlc/validators/adlc_cli.py").write_text(f"VERSION = {version!r}\n" + FAKE_CLI, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "develop", str(src)], check=True)
    commit(src, "v" + version)
    return src


def module(tmp_path, onboarded=True):
    m = tmp_path / "module"
    (m / ".cursor").mkdir(parents=True)
    shutil.copy(TPL / "adlc.py", m / ".cursor" / "adlc.py")
    subprocess.run(["git", "init", "-q", str(m)], check=True)
    if onboarded:
        (m / ".adlc").mkdir()
        (m / ".adlc/module.yaml").write_text("module: mod\nroles:\n  development: []\n", encoding="utf-8")
    commit(m, "init") if any(m.iterdir()) else None
    return m


def run(m, args, env, stdin=""):
    e = {k: v for k, v in os.environ.items() if not k.startswith("ADLC") or k == "ADLC_HOME"}   # I119: not ~/.adlc
    e.update(env)
    return subprocess.run([sys.executable, str(m / ".cursor" / "adlc.py"), *args], input=stdin,
                          capture_output=True, text=True, env=e, cwd=str(m))


def test_fetches_once_caches_and_refreshes_when_due(tmp_path):
    src = source_repo(tmp_path)
    m = module(tmp_path)
    env = {"ADLC_SOURCE": str(src), "ADLC_HOME": str(tmp_path / "home")}
    where = run(m, ["where"], env)
    assert where.returncode == 0 and where.stdout.strip().endswith("adlc")
    out = json.loads(run(m, ["hook", "shell"], env, '{"command": "ls"}').stdout)
    assert out["args"] == ["hook", "--cursor", "--plugin", "shell"] and out["stdin"] == '{"command": "ls"}'
    assert out["v"] == "1"
    (src / "adlc/validators/adlc_cli.py").write_text("VERSION = '2'\n" + FAKE_CLI, encoding="utf-8")
    commit(src, "v2")
    assert json.loads(run(m, ["hook", "shell"], env, "{}").stdout)["v"] == "1"                # within a day: cached copy
    env["ADLC_REFRESH_SECONDS"] = "0"
    assert json.loads(run(m, ["hook", "shell"], env, "{}").stdout)["v"] == "2"                # due: refreshed
    exclude = (m / ".git/info/exclude").read_text(encoding="utf-8")
    assert ".cursor/adlc.local.json" in exclude and ".adlc-work/" in exclude


def test_offline_never_blocks(tmp_path):
    m = module(tmp_path)
    env = {"ADLC_SOURCE": str(tmp_path / "missing"), "ADLC_HOME": str(tmp_path / "home")}
    assert json.loads(run(m, ["hook", "shell"], env, '{"command": "git status"}').stdout) == {"permission": "allow"}
    assert "could not be fetched" in json.loads(run(m, ["hook", "session"], env, "{}").stdout)["additional_context"]
    assert run(m, ["where"], env).returncode == 2


def test_off_switches(tmp_path):
    src = source_repo(tmp_path)
    m = module(tmp_path)
    env = {"ADLC_SOURCE": str(src), "ADLC_HOME": str(tmp_path / "home")}
    assert json.loads(run(m, ["hook", "shell"], {**env, "ADLC": "off"}, "{}").stdout) == {"permission": "allow"}
    denied = json.loads(run(m, ["hook", "shell"], {**env, "ADLC": "off"},
                            '{"command": "git push --force origin HEAD"}').stdout)
    assert denied["permission"] == "deny"
    continued = json.loads(run(m, ["hook", "shell"], {**env, "ADLC": "off"},
                               json.dumps({"command": "git push \\\r\n --force origin HEAD"})).stdout)
    assert continued["permission"] == "deny"
    quoted = json.loads(run(m, ["hook", "shell"], {**env, "ADLC": "off"},
                            json.dumps({"command": 'echo {"password": "hunter2"}'})).stdout)
    assert quoted["permission"] == "deny"
    message = json.loads(run(m, ["hook", "shell"], {**env, "ADLC": "off"},
                             json.dumps({"command": 'git commit -m "fix password reset flow"'})).stdout)
    assert message["permission"] == "allow"
    embedded = json.loads(run(m, ["hook", "shell"], {**env, "ADLC": "off"},
                              json.dumps({"command": 'git commit -m "password=hunter2"'})).stdout)
    assert embedded["permission"] == "allow"
    (m / ".cursor/adlc.local.json").write_text('{"enabled": false}', encoding="utf-8")
    assert json.loads(run(m, ["hook", "shell"], env, "{}").stdout) == {"permission": "allow"}
    assert not (tmp_path / "home/cache").exists() or not any((tmp_path / "home/cache").iterdir())   # nothing fetched


def test_local_file_selects_source_and_ref(tmp_path):
    src = source_repo(tmp_path)
    git(src, "switch", "-q", "-c", "feature")
    (src / "adlc/validators/adlc_cli.py").write_text("VERSION = 'feature'\n" + FAKE_CLI, encoding="utf-8")
    commit(src, "feature")
    m = module(tmp_path)
    (m / ".cursor/adlc.local.json").write_text(json.dumps({"source": str(src), "ref": "feature"}), encoding="utf-8")
    out = run(m, ["hook", "shell"], {"ADLC_HOME": str(tmp_path / "home")}, "{}")
    assert json.loads(out.stdout)["v"] == "feature"


def test_broken_core_asks_instead_of_blocking(tmp_path):
    src = source_repo(tmp_path)
    (src / "adlc/validators/adlc_cli.py").write_text("raise SystemExit('No module named yaml')\n", encoding="utf-8")
    commit(src, "broken")
    m = module(tmp_path)
    out = json.loads(run(m, ["hook", "shell"], {"ADLC_SOURCE": str(src), "ADLC_HOME": str(tmp_path / "home")},
                         "{}").stdout)
    assert out["permission"] == "ask" and "pyyaml" in out["user_message"]


def test_real_guard_through_cursor_payloads(tmp_path):
    """With the real ADLC Framework core: Cursor payloads (which also carry hook_event_name) get Cursor-format answers."""
    m = module(tmp_path)
    env = {"ADLC_CORE": str(ROOT)}
    shell = {"hook_event_name": "beforeShellExecution", "command": "git push --force origin HEAD", "cwd": str(m)}
    out = json.loads(run(m, ["hook", "shell"], env, json.dumps(shell)).stdout)
    assert out["permission"] == "deny" and "GRD-002" in out["agent_message"]
    ok = {"hook_event_name": "beforeShellExecution", "command": "git status", "cwd": str(m)}
    assert json.loads(run(m, ["hook", "shell"], env, json.dumps(ok)).stdout)["permission"] == "allow"
    ctx = json.loads(run(m, ["hook", "session"], env, json.dumps({"hook_event_name": "sessionStart", "cwd": str(m)})).stdout)
    assert "ADLC Framework is ACTIVE" in ctx["additional_context"] and "adlc.py rule" in ctx["additional_context"]
    rule = run(m, ["rule"], env)
    assert rule.returncode == 0 and "{{CORE}}" not in rule.stdout and "python -m adlc" not in rule.stdout
    assert "python .cursor/adlc.py manifest" in rule.stdout


def test_real_guard_leaves_other_repos_alone(tmp_path):
    m = module(tmp_path, onboarded=False)
    shell = {"hook_event_name": "beforeShellExecution", "command": "git push --force", "cwd": str(m)}
    out = json.loads(run(m, ["hook", "shell"], {"ADLC_CORE": str(ROOT)}, json.dumps(shell)).stdout)
    assert out["permission"] == "allow"
    session = {"hook_event_name": "sessionStart", "cwd": str(m)}
    assert json.loads(run(m, ["hook", "session"], {"ADLC_CORE": str(ROOT)}, json.dumps(session)).stdout) == {}   # silent, not "failed"


def test_module_templates_are_portable():
    hooks = json.loads((TPL / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    commands = [h["command"] for group in hooks.values() for h in group]
    assert commands and all(c.startswith("python .cursor/adlc.py hook ") for c in commands)
    assert all(h.get("failClosed") for h in hooks["beforeShellExecution"] + hooks["preToolUse"])
    shell = [h for h in hooks["preToolUse"] if h.get("matcher") == "Shell"]
    assert shell == [{"command": "python .cursor/adlc.py hook shell", "matcher": "Shell", "failClosed": True}]
    rule = (TPL / "adlc.mdc").read_text(encoding="utf-8")
    assert "alwaysApply: true" in rule and "{{CORE}}" not in rule and ":/" not in rule
    boot = (TPL / "adlc.py").read_text(encoding="utf-8")
    assert "import yaml" not in boot and 'SOURCE = "https://github.com/mosip/mosip-labs.git"' in boot


def test_outside_git_writes_nothing(tmp_path):
    m = tmp_path / "plain"
    (m / ".cursor").mkdir(parents=True)
    shutil.copy(TPL / "adlc.py", m / ".cursor" / "adlc.py")
    out = run(m, ["hook", "shell"], {"ADLC_CORE": str(ROOT)}, json.dumps({"command": "ls", "cwd": str(m)}))
    assert json.loads(out.stdout) == {"permission": "allow"}
    assert sorted(p.name for p in m.iterdir()) == [".cursor"]          # no stray info/exclude


def test_cursor_session_names_cursor_switches_not_claude(tmp_path):
    m = module(tmp_path)
    ctx = json.loads(run(m, ["hook", "session"], {"ADLC_CORE": str(ROOT)},
                         json.dumps({"hook_event_name": "sessionStart", "cwd": str(m)})).stdout)["additional_context"]
    assert ".cursor/adlc.local.json" in ctx and ".claude/settings.local.json" not in ctx and "adlc skill" not in ctx
