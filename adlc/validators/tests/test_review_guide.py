"""I145: a reviewer guide that says which files moved, which are new, and why each new source file exists."""
from pathlib import Path

from test_sdlc import commit_all, git, ids  # noqa: F401

from adlc import review_guide

BODY = "\n".join(f"    int f{i}() {{ return {i}; }}" for i in range(20))


def _repo(tmp_path):
    r = tmp_path / "repo"
    old = r / "svc-old" / "src" / "main" / "java" / "x"
    old.mkdir(parents=True)
    git(r, "init", "-q")
    (old / "Moved.java").write_text(f"class Moved {{\n{BODY}\n}}\n", encoding="utf-8")
    (old / "Edited.java").write_text(f"class Edited {{\n{BODY}\n}}\n", encoding="utf-8")
    (old / "Gone.java").write_text("class Gone {}\n", encoding="utf-8")
    (r / "README.md").write_text("# svc\n", encoding="utf-8")
    commit_all(r, "base")
    base = git(r, "rev-parse", "HEAD").strip()
    new = r / "admin" / "src" / "main" / "java" / "x"
    new.mkdir(parents=True)
    (new / "Moved.java").write_text((old / "Moved.java").read_text(encoding="utf-8"), encoding="utf-8")
    (new / "Edited.java").write_text(f"class Edited {{\n{BODY}\n    int extra() {{ return 0; }}\n}}\n", encoding="utf-8")
    (new / "ModuleConfig.java").write_text("class ModuleConfig {}\n", encoding="utf-8")
    test = r / "admin" / "src" / "test" / "java" / "x"
    test.mkdir(parents=True)
    (test / "ModuleConfigTest.java").write_text("class ModuleConfigTest {}\n", encoding="utf-8")
    for f in ("Moved.java", "Edited.java", "Gone.java"):
        (old / f).unlink()
    (r / "README.md").write_text("# svc\nnow in admin\n", encoding="utf-8")
    commit_all(r, "merge")
    return r, base


def test_files_are_grouped_by_content(tmp_path):
    r, base = _repo(tmp_path)
    g = review_guide.classify(str(r), base)
    assert g["moved"] == [("admin/src/main/java/x/Moved.java", "svc-old/src/main/java/x/Moved.java")]
    assert [(p, o) for p, o, _a, _d in g["moved_edited"]] == [
        ("admin/src/main/java/x/Edited.java", "svc-old/src/main/java/x/Edited.java")]
    assert g["moved_edited"][0][2:] == (1, 0)
    assert sorted(g["new"]) == ["admin/src/main/java/x/ModuleConfig.java", "admin/src/test/java/x/ModuleConfigTest.java"]
    assert [p for p, *_ in g["edited"]] == ["README.md"]
    assert g["deleted"] == ["svc-old/src/main/java/x/Gone.java"]


def test_new_and_edited_source_needs_a_why_and_tests_do_not(tmp_path):
    r, base = _repo(tmp_path)
    out = tmp_path / "guide.md"
    res = review_guide.run(str(r), base, str(out))
    assert res.status == "PASS" and "RVG-001" in ids(res)
    text = res.to_text()
    assert "ModuleConfig.java" in text and "Edited.java" in text and "ModuleConfigTest" not in text
    why = tmp_path / "why.yaml"
    why.write_text("admin/src/main/java/x/ModuleConfig.java: brings the module in behind its on/off switch\n"
                   "admin/src/main/java/x/Edited.java: adds extra() for the merged module\n", encoding="utf-8")
    res = review_guide.run(str(r), base, str(out), str(why))
    assert "RVG-001" not in ids(res), res.to_text()
    guide = out.read_text(encoding="utf-8")
    assert "brings the module in behind its on/off switch" in guide
    assert "| `svc-old` | `admin` | 1 |" in guide


def test_a_why_for_a_path_outside_the_change_is_named(tmp_path):
    r, base = _repo(tmp_path)
    why = tmp_path / "why.yaml"
    why.write_text("admin/src/main/java/x/Typo.java: nothing\n", encoding="utf-8")
    res = review_guide.run(str(r), base, None, str(why))
    assert "RVG-003" in ids(res) and "Typo.java" in res.to_text()


def test_a_base_that_does_not_exist_blocks(tmp_path):
    r, _ = _repo(tmp_path)
    res = review_guide.run(str(r), "no-such-ref")
    assert res.status == "FAIL" and "RVG-004" in ids(res)
