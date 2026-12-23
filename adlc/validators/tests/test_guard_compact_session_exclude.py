"""B218: GRD-004 sees a write into an ignore file, not any `>`. B216: a move right after /compact is not stopped
again. I161: the session-start note names a mid-change task. I164: the person's `exclude add` line."""
from __future__ import annotations

import json
import subprocess

from test_sdlc import doc, write

from adlc import guard, records, usage


def test_reading_an_ignore_file_with_a_redirect_is_not_an_edit():
    assert not guard._writes_ignore("grep -ne x .gitignore .git/info/exclude 2>/dev/null")
    assert not guard._writes_ignore("git check-ignore -v a > /tmp/o.txt; cat .gitignore")
    assert not guard._writes_ignore("git diff -- .gitignore > /tmp/d")


def test_writing_an_ignore_file_still_is():
    for c in ("echo x >> .git/info/exclude", "printf a > .gitignore", "echo a | tee -a .git/info/exclude",
              "sed -i s/a/b/ .gitignore", "set-content .gitignore x", "cp /tmp/x .gitignore"):
        assert guard._writes_ignore(c), c
    assert guard.classify_shell("echo /.adlc/ >> .git/info/exclude") == "deny_exclude"


def _line(kind, ctx=None):
    if kind == "compact":
        return json.dumps({"type": "system", "subtype": "compact_boundary"})
    return json.dumps({"message": {"usage": {"input_tokens": ctx, "cache_creation_input_tokens": 0,
                                             "cache_read_input_tokens": 0}}})


def test_a_move_just_after_a_compact_goes_on(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ADLC_SUBAGENT", raising=False)
    tr = tmp_path / "s.jsonl"
    d = doc(usage={"budget": {"context_warn": 150000}}, usage_transcripts=[str(tr)])
    m = write(tmp_path, d)
    tr.write_text("\n".join([_line("u", 170000), _line("compact"), _line("u", 140000), _line("u", 154000)]) + "\n",
                  encoding="utf-8")
    assert usage.compact_required(m, d) == ""                                     # 154k is within 40k of 140k
    tr.write_text("\n".join([_line("compact"), _line("u", 100000), _line("u", 160000)]) + "\n", encoding="utf-8")
    why = usage.compact_required(m, d)
    assert "160,000" in why and "right after the last /compact it was 100,000" in why
    tr.write_text(_line("u", 160000) + "\n", encoding="utf-8")                    # no compact yet: still stops
    assert "160,000" in usage.compact_required(m, d)


def _repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    return r


def test_the_person_adds_an_exclude_rule(tmp_path):
    r = _repo(tmp_path)
    d = doc()
    d.setdefault("scope", {})["repositories"] = [{"name": "r", "path": str(r)}]
    m = write(tmp_path, d)
    assert records.exclude_add(m, "/.adlc/", "claude", "x").status == "FAIL"          # an agent cannot
    assert records.exclude_add(m, "!keep", "Mohanachandran S", "x").status == "FAIL"   # no negation
    assert records.exclude_add(m, "/.adlc/", "Mohanachandran S", "ADLC files stay local").status != "FAIL"
    assert records.exclude_add(m, "/.adlc/", "Mohanachandran S", "again").status != "FAIL"
    text = (r / ".git/info/exclude").read_text(encoding="utf-8")
    assert text.splitlines().count("/.adlc/") == 1
    acts = [a for a in json.loads(open(m, encoding="utf-8").read())["approvals"] if a["action"] == "ignore_file_edit"]
    assert acts[0]["approver"] == "Mohanachandran S"


def test_exclude_add_is_a_person_decision():
    assert guard.person_decision("adlc exclude add --id T --pattern /.adlc/ --approver x --reason y")
