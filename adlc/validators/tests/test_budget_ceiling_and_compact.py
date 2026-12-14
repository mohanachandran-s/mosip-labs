"""B102 and I58: the task list shows the budgeted number; a token_budget exception has a ceiling; a stage change with a
long main context waits for /compact.

B102: `task list` printed the raw total (cache reads at full weight) against a cap that is compared with `weighted`.
I58: a token_budget exception with no --budget-limit waived every token after it (T3: 8.78M when recorded, 49.2M at
commit against 8M), and USE-013 asked for /compact at 150k as a warning while the context reached 389k.
"""
import json
from pathlib import Path

from test_sdlc import doc, ids, write  # noqa: F401

from adlc import decide, manifest, records, task, usage
from adlc.result import BLOCK, WARN

EXC = {"action": "gate_exception", "gate": "token_budget", "approver": "mohan", "reason": "continue",
       "scope": "task", "timestamp": "2026-11-19T10:05:00Z"}


def _usage_json(folder: Path, budgeted: int, per_task: int = 8_000_000, total: int = 0) -> None:
    (folder / "usage.json").write_text(json.dumps({
        "budget": {"per_task": per_task, "metric": "weighted", "context_warn": 150_000},
        "overall": {"total": total or budgeted * 8, "weighted": budgeted, "budgeted": budgeted},
    }), encoding="utf-8")


# --- B102 ------------------------------------------------------------------------------------------------------------

def test_task_list_shows_the_budgeted_metric_not_the_raw_total(tmp_path, monkeypatch):
    monkeypatch.setattr(task, "tasks_root", lambda: tmp_path)
    (tmp_path / "T3").mkdir()
    _usage_json(tmp_path / "T3", 49_230_128, total=380_956_540)
    note = task._budget_note({"task_id": "T3"})
    assert note == "tokens weighted 49,230,128/8,000,000 (6.2x)"
    assert "380" not in note
    _usage_json(tmp_path / "T3", 2_000_000)
    assert task._budget_note({"task_id": "T3"}) == "tokens weighted 2,000,000/8,000,000"


# --- I58: the exception ceiling ---------------------------------------------------------------------------------------

def test_exception_ceiling_rules():
    assert usage.exception_ceiling({**EXC, "budget_limit": 60}, 10) == (60, "its --budget-limit")
    limit, basis = usage.exception_ceiling({**EXC, "budget_spent": 8_780_000}, 8_000_000)
    assert limit == 16_780_000 and "8,780,000 spent" in basis
    limit, basis = usage.exception_ceiling(EXC, 8_000_000)
    assert limit == 16_000_000 and "twice per_task" in basis


def _over(tmp_path, spent_now, exc):
    tr = tmp_path / "s.jsonl"
    tr.write_text(json.dumps({"timestamp": "2026-11-19T10:01:00Z", "message": {"id": "a", "model": "m", "usage": {
        "input_tokens": spent_now, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
        "output_tokens": 0}}}), encoding="utf-8")
    d = doc(current_state="INTAKE", started_at="2026-11-19T10:00:00Z", exceptions=[exc],
            usage={"budget": {"per_task": 1000, "per_state": 100_000}})
    return usage.report(write(tmp_path, d), [str(tr)])


def test_a_limitless_exception_covers_one_more_budget_then_blocks(tmp_path):
    use003 = [f for f in _over(tmp_path, 1500, {**EXC, "budget_spent": 1200}).findings if f.rule_id == "USE-003"][0]
    assert use003.severity == WARN                                      # 1500 <= 1200 + 1000
    use003 = [f for f in _over(tmp_path, 2500, {**EXC, "budget_spent": 1200}).findings if f.rule_id == "USE-003"][0]
    assert use003.severity == BLOCK and "past the 2,200" in use003.message and "1,200 spent" in use003.message


def test_an_older_exception_with_no_recorded_spend_covers_twice_per_task(tmp_path):
    assert [f for f in _over(tmp_path, 1900, EXC).findings if f.rule_id == "USE-003"][0].severity == WARN
    use003 = [f for f in _over(tmp_path, 2100, EXC).findings if f.rule_id == "USE-003"][0]
    assert use003.severity == BLOCK and "twice per_task" in use003.message


def test_transition_blocks_past_the_exception_ceiling(tmp_path):
    m = write(tmp_path, doc(exceptions=[{**EXC, "budget_spent": 8_780_000}]))
    _usage_json(tmp_path, 49_230_128)
    res = manifest.Result("t")
    manifest._over_budget(m, json.loads(Path(m).read_text()), res)
    f = [x for x in res.findings if x.rule_id == "USE-003"][0]
    assert f.severity == BLOCK and "16,780,000" in f.message and "decides again" in f.remediation
    _usage_json(tmp_path, 12_000_000)
    res = manifest.Result("t")
    manifest._over_budget(m, json.loads(Path(m).read_text()), res)
    assert not res.findings                                             # inside the ceiling: the person's yes holds


def test_recording_a_token_budget_exception_stores_the_spend_so_far(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    _usage_json(tmp_path, 8_780_000)
    res = records.approval_add(m, "gate_exception", "mohan", "continue", "task", gate="token_budget", exception=True,
                               no_follow_up="spend decision")
    assert res.status != "FAIL", res.to_text()
    saved = json.loads(Path(m).read_text(encoding="utf-8"))["exceptions"][-1]
    assert saved["budget_spent"] == 8_780_000 and "budget_limit" not in saved


def test_decide_passes_a_budget_limit(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m = write(tmp_path, doc())
    f = tmp_path / "d.yaml"
    f.write_text("by: Mohan\nsource: chat\nexceptions:\n  - {gate: token_budget, reason: T2 is large, "
                 "budget_limit: 60000000, no_follow_up: spend decision}\n", encoding="utf-8")
    assert decide.run(m, str(f), apply=True).status != "FAIL"
    saved = json.loads(Path(m).read_text(encoding="utf-8"))["exceptions"][-1]
    assert saved["budget_limit"] == 60_000_000


# --- I58: compact before a forward stage change -----------------------------------------------------------------------

def _call(ctx, mid):
    return json.dumps({"timestamp": "2026-12-03T11:00:00Z", "message": {"id": mid, "model": "m", "usage": {
        "input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": ctx - 1010,
        "output_tokens": 50}}})


def _session(tmp_path, *contexts):
    tr = tmp_path / "main.jsonl"
    tr.write_text("\n".join(_call(c, f"m{i}") for i, c in enumerate(contexts)) + "\n", encoding="utf-8")
    return write(tmp_path, doc(usage_transcripts=[str(tr)])), tr


def test_forward_transition_with_a_long_main_context_waits_for_compact(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m, tr = _session(tmp_path, 120_000, 489_320)       # I116: over context_warn_1m too (a call past 200k shows 1M)
    res = manifest.transition(m, "DESIGN")
    f = [x for x in res.findings if x.rule_id == "USE-019"][0]
    assert f.severity == BLOCK and "489,320" in f.message and "/compact" in f.remediation
    with tr.open("a", encoding="utf-8") as fh:                          # after /compact the next call is small
        fh.write(_call(62_000, "m9") + "\n")
    assert "USE-019" not in ids(manifest.transition(m, "DESIGN"))


def test_going_back_waiting_or_outside_claude_code_is_never_held(tmp_path, monkeypatch):
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    m, _ = _session(tmp_path, 389_320)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert "USE-019" not in ids(manifest.transition(m, "ACCEPTANCE_REVIEW"))     # backwards
    monkeypatch.delenv("CLAUDECODE", raising=False)
    assert "USE-019" not in ids(manifest.transition(m, "DESIGN"))                # Cursor or a plain terminal


def test_no_transcript_means_no_compact_check(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "nothing"))
    m = write(tmp_path, doc())
    assert usage.current_context(m, json.loads(Path(m).read_text())) is None
    assert "USE-019" not in ids(manifest.transition(m, "DESIGN"))


# --- I116: a 1M-context session compacts at context_warn_1m, a 200k session still at context_warn -------------------

def test_a_1m_session_is_not_held_at_150k(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    monkeypatch.setenv("ADLC_CONTEXT_WINDOW", "1000000")
    m, _ = _session(tmp_path, 179_000)                                  # PMS-INTO-ADMIN's second forced compact
    assert "USE-019" not in ids(manifest.transition(m, "DESIGN"))


def test_a_call_past_200k_shows_the_1m_window(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    monkeypatch.delenv("ADLC_CONTEXT_WINDOW", raising=False)
    m, _ = _session(tmp_path, 260_000, 30_000, 179_000)                 # compacted once, growing again
    assert "USE-019" not in ids(manifest.transition(m, "DESIGN"))


def test_a_200k_session_still_compacts_at_context_warn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    monkeypatch.delenv("ADLC_CONTEXT_WINDOW", raising=False)
    m, _ = _session(tmp_path, 120_000, 179_000)
    f = [x for x in manifest.transition(m, "DESIGN").findings if x.rule_id == "USE-019"][0]
    assert f.severity == BLOCK and "context_warn 150,000" in f.message


def test_a_1m_session_past_context_warn_1m_still_compacts(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    monkeypatch.setenv("ADLC_CONTEXT_WINDOW", "1000000")
    m, _ = _session(tmp_path, 420_000)
    f = [x for x in manifest.transition(m, "DESIGN").findings if x.rule_id == "USE-019"][0]
    assert f.severity == BLOCK and "context_warn_1m 400,000" in f.message
