"""B163: a changed class the module's jacoco-maven-plugin <excludes> leave out is not DCV-002. Only the excludes at
the base count, so a branch cannot add one to leave its own lines unmeasured."""
from __future__ import annotations

import subprocess
from pathlib import Path

from crewline import diff_coverage

POM = """<project><build><plugins>
<plugin><groupId>x</groupId><artifactId>other</artifactId><configuration><excludes><exclude>**/svc/**</exclude></excludes></configuration></plugin>
<plugin><groupId>org.jacoco</groupId><artifactId>jacoco-maven-plugin</artifactId>
<configuration><excludes><exclude>**/config/**</exclude>%s</excludes></configuration></plugin>
</plugins></build></project>"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _src(repo: Path, rel: str, body: str) -> None:
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8")


def test_base_jacoco_excludes_only(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _src(repo, "mod/pom.xml", POM % "")
    _src(repo, "mod/src/main/java/a/config/C.java", "class C {}\n")
    _src(repo, "mod/src/main/java/a/svc/S.java", "class S {}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD").strip()
    _src(repo, "mod/pom.xml", POM % "<exclude>**/svc/**</exclude>")     # the branch adds an exclude
    jacoco = tmp_path / "jacoco.xml"
    jacoco.write_text('<report name="r"><package name="b"><sourcefile name="X.java"><line nr="1" mi="0" ci="1"/>'
                      '</sourcefile></package></report>', encoding="utf-8")
    _src(repo, "mod/src/main/java/a/config/C.java", "class C {\n int x = 1;\n}\n")
    _src(repo, "mod/src/main/java/a/svc/S.java", "class S {\n int y = 2;\n}\n")
    assert "**/config/**" in diff_coverage._base_excluded(str(repo), base, "mod/src/main/java/a/config/C.java")
    assert diff_coverage._base_excluded(str(repo), base, "mod/src/main/java/a/svc/S.java") == ""
    res = diff_coverage.run(str(repo), base, str(jacoco))
    rules = {(f.rule_id, f.path) for f in res.findings}
    assert ("DCV-006", "mod/src/main/java/a/config/C.java") in rules
    assert ("DCV-002", "mod/src/main/java/a/svc/S.java") in rules
    assert ("DCV-002", "mod/src/main/java/a/config/C.java") not in rules


def test_dcv002_names_the_module_to_measure(tmp_path):
    """B164: an admin --jacoco left 38 DCV-002 on pms/partner files with no hint; the fix names the module."""
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _src(repo, "pms/partner/svc/src/main/java/a/P.java", "class P {}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD").strip()
    jacoco = tmp_path / "jacoco.xml"
    jacoco.write_text('<report name="r"><package name="b"><sourcefile name="X.java"><line nr="1" mi="0" ci="1"/>'
                      '</sourcefile></package></report>', encoding="utf-8")
    _src(repo, "pms/partner/svc/src/main/java/a/P.java", "class P {\n int x = 1;\n}\n")
    res = diff_coverage.run(str(repo), base, str(jacoco))
    dcv = [f for f in res.findings if f.rule_id == "DCV-002"]
    assert dcv and res.status == "FAIL"                            # still blocks: the file is not measured
    assert "--include 'pms/partner/svc/**'" in dcv[0].remediation
    assert "pms/partner/svc's report" in dcv[0].remediation
