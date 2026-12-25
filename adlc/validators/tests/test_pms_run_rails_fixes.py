"""Fixes from the partner-management-services run on ADLC Framework 0.11.x (B73, B74, B80, B87, B89, B93, B95, B96, B97).

B97: no subagent could submit or write its packet (GRD-014/015 read ADLC_SUBAGENT, nothing set it in the hook).
     The hook now sets it from Claude Code's `agent_id`; a command that sets it itself is refused (GRD-017).
B73: GRD-016 refused read-only `sed -n` and sed in a pipe. B74: `deny_manifest` refused reading the manifest.
B80: the after-command scope check ignored scope_change grants and repeated every finding after every command.
B87: `bash` resolving to WSL on Windows is named before the run. B89: TestRig counts are read, JUnit is summed.
B93: the `<path> sha256:<fp> reason` allow-list form is honoured again, and lines that fit no form are reported.
B99: a `cat > packet <<EOF` whose text names task-manifest.json was refused as a manifest write.
B95: `--id` outside the task's repository says where it looked. B96: re-recording a rule approval replaces the row.
"""
import io
import json
import os
import sys

import yaml
from test_sdlc import commit_all, doc, git, ids, write  # noqa: F401

from adlc import evidence, expected_diff, guard, hook, secrets_scan
from adlc.result import BLOCK, WARN


# --- B97 ---------------------------------------------------------------------------------------------------------

def test_precompact_writes_plain_text_for_the_summary(monkeypatch, tmp_path):
    """Claude Code reads a PreCompact hook's plain stdout as compaction instructions; JSON systemMessage is dropped."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"hook_event_name": "PreCompact"})))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert hook.main(["precompact", "--claude"]) == 0
    text = out.getvalue()
    assert text.startswith("ADLC Framework resume written before compact") and not text.lstrip().startswith("{")


def test_hook_marks_a_subagent_call_from_agent_id(monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    hook._mark_subagent({"agent_id": "a5f7", "tool_name": "Write"})
    assert os.environ.get("ADLC_SUBAGENT") == "1"
    hook._mark_subagent({"tool_name": "Write"})                     # main session: cleared, even if inherited
    assert "ADLC_SUBAGENT" not in os.environ


def test_packet_write_allowed_for_a_subagent_only(monkeypatch, tmp_path):
    packet = str(tmp_path / "tasks" / "T-1" / "packets" / "FRESH_CONTEXT_REVIEW.md")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    assert "GRD-015" in ids(guard._check_write(packet))
    monkeypatch.setenv("ADLC_SUBAGENT", "1")
    assert "GRD-015" not in ids(guard._check_write(packet))


def test_main_session_cannot_set_the_subagent_marker_itself(monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    res = guard.check_shell("ADLC_SUBAGENT=1 adlc review record --review design_readiness --result PASS", None)
    assert "GRD-017" in ids(res)
    monkeypatch.setenv("ADLC_SUBAGENT", "1")                    # the hook marked a real subagent call
    assert "GRD-017" not in ids(guard.check_shell("ADLC_SUBAGENT=1 adlc packet submit --state X", None))


# --- B73 / B74 ---------------------------------------------------------------------------------------------------

def test_sed_reads_are_not_source_edits():
    assert not guard._sed_edits_source("sed -n 910,940p partner/x/src/main/java/A.java")
    assert not guard._sed_edits_source("grep -rl '@Entity' src/main | sed 's#src/##'")
    assert guard._sed_edits_source("sed -i 's/a/b/' partner/x/src/main/java/A.java")
    assert guard._sed_edits_source("sed 's/a/b/' in.txt > src/main/java/A.java")


def test_reading_the_manifest_is_not_a_write():
    read = "python -c \"import json;d=json.load(open('.adlc-work/tasks/T/task-manifest.json'))\""
    assert guard._classify_one(read) != "deny_manifest"
    write_ = "python -c \"open('.adlc-work/tasks/T/task-manifest.json','w').write('{}')\""
    assert guard._classify_one(write_) == "deny_manifest"


# --- B80 ---------------------------------------------------------------------------------------------------------

def test_post_shell_honours_scope_grants_and_reports_once(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    commit_all(repo, "base")
    d = doc(scope={"module": "m", "approved_paths": ["local/**"],
                   "repositories": [{"name": "r", "path": str(repo)}]},
            approvals=[{"action": "scope_change", "approver": "mohan", "reason": "r", "scope": "api-test/**",
                        "timestamp": "2026-12-03T00:00:00Z"}], current_state="IMPLEMENTATION")   # B229
    m = write(tmp_path, d)
    (repo / "api-test").mkdir()
    (repo / "api-test" / "pom.xml").write_text("<p/>\n", encoding="utf-8")
    (repo / "other.txt").write_text("o\n", encoding="utf-8")
    first = guard.post_shell(m)
    assert not any("api-test" in (f.path or "") for f in first.findings)      # granted
    assert any(f.rule_id == "GRD-011" and f.path == "other.txt" for f in first.findings)
    assert not any(f.rule_id == "GRD-011" for f in guard.post_shell(m).findings)   # not repeated


def test_post_shell_reads_the_template_and_the_module_config_once(tmp_path, monkeypatch):
    """MERGE-PRODUCTION-CONFIG has 2,478 changed files; both were read again for each one, so the hook was cut off at
    its 30 s limit and reported nothing."""
    from adlc import brief, manifest
    repo = tmp_path / "repo"
    (repo / ".adlc").mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / "Old.java").write_text("class Old {}\n", encoding="utf-8")
    (repo / ".adlc" / "module.yaml").write_text("module: m\nfrozen:\n  - Old.java\n", encoding="utf-8")
    commit_all(repo, "base")
    (repo / "Old.java").write_text("class Old { int x; }\n", encoding="utf-8")
    for i in range(30):
        (repo / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    calls = {"template": 0, "config": 0}
    template, globs = manifest.load_template, brief.frozen_globs

    def count(name, fn):
        def run(*args):
            calls[name] += 1
            return fn(*args)
        return run
    monkeypatch.setattr(manifest, "load_template", count("template", template))
    monkeypatch.setattr(brief, "frozen_globs", count("config", globs))
    scope = {"module": "m", "approved_paths": ["local/**"], "base_commit": git(repo, "rev-parse", "HEAD").strip(),
             "repositories": [{"name": "r", "path": str(repo)}]}
    for state in ("IMPLEMENTATION", "INPUT_VALIDATION"):
        calls.update(template=0, config=0)
        (tmp_path / state).mkdir()
        res = guard.post_shell(write(tmp_path / state, doc(scope=scope, current_state=state)))
        assert calls == {"template": 1, "config": 1}
        found = {(f.rule_id, f.path) for f in res.findings}
        assert ("GRD-022", "Old.java") in found                        # still refused
        assert {p for r, p in found if r == "GRD-011"} == {f"f{i}.txt" for i in range(30)}
        assert ("GRD-024" in {r for r, _ in found}) == (state == "INPUT_VALIDATION")


# --- B87 / B89 ---------------------------------------------------------------------------------------------------

def test_testrig_counts_from_testng_results_and_log(tmp_path):
    log = tmp_path / "run.log"
    log.write_text("…\nTestRig: total=1955 passed=1955 failed=0 skipped=0\n", encoding="utf-8")
    assert evidence.case_counts(log, None) == {"total": 1955, "passed": 1955, "failed": 0, "skipped": 0}
    xml = tmp_path / "testng-results.xml"
    xml.write_text('<?xml version="1.0"?>\n<testng-results ignored="0" total="400" passed="399" failed="1" '
                   'skipped="0">\n</testng-results>\n', encoding="utf-8")
    assert evidence.case_counts(tmp_path / "missing.log", str(xml)) == {
        "total": 400, "passed": 399, "failed": 1, "skipped": 0}


def test_junit_folder_is_summed_not_maxed(tmp_path):
    folder = tmp_path / "junitreports"
    folder.mkdir()
    for i, n in enumerate([300, 200] + [1] * 25):                           # more than 20 files, all read
        (folder / f"TEST-{i}.xml").write_text(f'<testsuite name="s{i}" tests="{n}" failures="0" errors="0" '
                                              f'skipped="0"></testsuite>\n', encoding="utf-8")
    assert evidence.case_counts(tmp_path / "none.log", str(folder))["total"] == 525


def test_wsl_bash_is_named(monkeypatch):
    monkeypatch.setattr(evidence.os, "name", "nt")
    import shutil
    monkeypatch.setattr(shutil, "which", lambda c: r"C:\WINDOWS\system32\bash.exe")
    assert "WSL" in evidence._wsl_bash(["bash", "./run-local.sh"])
    monkeypatch.setattr(shutil, "which", lambda c: r"C:\Program Files\Git\bin\bash.exe")
    assert evidence._wsl_bash(["bash", "./run-local.sh"]) == ""


# --- B93 ---------------------------------------------------------------------------------------------------------

def test_allow_list_path_and_fingerprint_pair_and_ignored_lines(tmp_path):
    (tmp_path / ".adlc").mkdir()
    fp = secrets_scan._fp("local-pass-1234")
    (tmp_path / ".adlc" / "secrets-allow.txt").write_text(
        f"conf/a.properties sha256:{fp} local dummy\nthis line fits no form\n", encoding="utf-8")
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / "a.properties").write_text("db.password=local-pass-1234\n", encoding="utf-8")
    (tmp_path / "conf" / "b.properties").write_text("db.password=local-pass-1234\n", encoding="utf-8")
    res = secrets_scan.run(["conf"], str(tmp_path), use_gitleaks=False)
    blocked = {f.path for f in res.findings if f.rule_id == "SEC-005" and f.severity == BLOCK}
    assert blocked == {"conf/b.properties"}                     # the pair allows the value in a.properties only
    assert any(f.rule_id == "SEC-009" and f.severity == WARN for f in res.findings)


# --- B96 ---------------------------------------------------------------------------------------------------------

def test_re_recording_a_rule_approval_replaces_the_row(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    f = str(tmp_path / "approvals.yaml")
    expected_diff.add_rule(f, "ROB-002", "Svc.java:919", "mohan", "decision 1a")
    expected_diff.add_rule(f, "ROB-002", "Svc.java:919", "mohan", "decision 1a", ac_id="AC-5")
    rows = yaml.safe_load(open(f, encoding="utf-8"))["approvals"]
    assert len(rows) == 1 and rows[0]["ac_id"] == "AC-5" and rows[0]["replaces"]["reason"] == "decision 1a"


# --- B99 ---------------------------------------------------------------------------------------------------------

def test_packet_heredoc_that_names_the_manifest_is_not_a_manifest_write():
    nl = chr(10)
    packet = nl.join(["cat > .adlc-work/tasks/T/packets/FRESH_CONTEXT_REVIEW.md <<'EOF'",
                      "Read task-manifest.json for the approvals; nothing here writes it > anywhere.", "EOF"])
    assert guard.classify_shell(packet) != "deny_manifest"
    into = nl.join(["cat > .adlc-work/tasks/T/task-manifest.json <<'EOF'", "{}", "EOF"])
    assert guard.classify_shell(into) == "deny_manifest"
    code = nl.join(["python - <<'EOF'", "open('.adlc-work/tasks/T/task-manifest.json','w').write('{}')", "EOF"])
    assert guard.classify_shell(code) == "deny_manifest"
