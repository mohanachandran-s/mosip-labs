"""B213: `adlc test-integrity --manifest <m> ... > $D/tin.txt` is not a manifest write (GRD-004 refused it in
ARCH-REVIEW-FIXES, so the session dropped --manifest and lost the approved test changes), and a test renamed with the
same body is a rename (TIN-013 INFO), not a removal (TIN-001 BLOCK)."""
from __future__ import annotations

import subprocess

from adlc import test_integrity
from adlc.guard import _writes_manifest

M = ".adlc-work/tasks/A/task-manifest.json"


def test_redirect_to_a_file_under_a_variable_is_not_the_manifest():
    cmd = (f"D=C:/scratch; adlc test-integrity --repo . --base abc --manifest {M} --strict 2>&1 | grep BLOCK "
           "| sort -u > $D/tin.txt; grep -c TIN $D/tin.txt")
    assert not _writes_manifest(cmd)


def test_a_bare_variable_or_the_manifest_itself_still_counts():
    assert _writes_manifest(f"M={M}; echo x > $M")
    assert _writes_manifest(f"cat {M} > $OUT")                      # $OUT unknown: could be the manifest
    assert _writes_manifest(f"echo x > {M}")
    assert _writes_manifest(f"python -c \"open('{M}','w').write('x')\"")


def _repo(tmp_path, text):
    repo = tmp_path / "r"
    (repo / "src/test/java/x").mkdir(parents=True)
    (repo / "src/test/java/x/ATest.java").write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return repo


SRC = "class ATest {\n    @Test\n    void %s() {\n        assertEquals(%s, f(\"{\"));\n    }\n}\n"


def test_same_body_rename_is_info(tmp_path):
    repo = _repo(tmp_path, SRC % ("oldName", "1"))
    (repo / "src/test/java/x/ATest.java").write_text(SRC % ("newName", "1"), encoding="utf-8")
    res = test_integrity.run(str(repo), "HEAD")
    ids = [f.rule_id for f in res.findings]
    assert "TIN-001" not in ids and "TIN-013" in ids and res.status == "PASS"


def test_rename_with_a_changed_body_still_blocks(tmp_path):
    repo = _repo(tmp_path, SRC % ("oldName", "1"))
    (repo / "src/test/java/x/ATest.java").write_text(SRC % ("newName", "2"), encoding="utf-8")
    res = test_integrity.run(str(repo), "HEAD")
    assert "TIN-001" in [f.rule_id for f in res.findings]
