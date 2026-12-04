"""B113: re-recording a run clears the old kept reports even when their paths pass Windows MAX_PATH.

On MOSIP-45835 `evidence/reports/unit/.../surefire-reports/TEST-io.mosip....xml` was 262-265 characters; shutil.rmtree
failed with WinError 145 and `crewline run` ended NOT_RUN, so the clean unit run could not be recorded.
"""
import os
import time
from pathlib import Path

from crewline import evidence


def _long_dir(base: Path) -> Path:
    d = base
    while len(str(d)) < 240:
        d = d / ("seg" * 8)
    return d


def test_old_reports_with_long_paths_are_replaced(tmp_path):
    out = tmp_path / "evidence" / "unit.json"
    dest = out.parent / "reports" / "unit"
    old_dir = _long_dir(dest)
    old = Path(evidence._win_long(old_dir))
    os.makedirs(old, exist_ok=True)
    (old / ("TEST-io.mosip.pms.test.partner.service.impl.PartnerManagementServiceImplTest" + ".xml")).write_text("old")

    work = tmp_path / "work" / "target" / "surefire-reports"
    work.mkdir(parents=True)
    since = time.time() - 1
    (work / "TEST-new.xml").write_text("<testsuite/>")

    kept, skipped, _ = evidence.keep_reports(out, tmp_path / "work", since, str(work))
    assert kept and not any("TEST-io.mosip" in k for k in kept)
    assert not any("PartnerManagementServiceImplTest" in str(p) for p in Path(evidence._win_long(dest)).rglob("*"))
