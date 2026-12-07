"""B130: a task evidence record comes from `crewline run`, never from a redirect or the Write tool (GRD-019)."""
from __future__ import annotations

import pytest

from crewline import guard

E = ".crewline-work/tasks/MOSIP-45835/evidence"


def _grd019(result) -> bool:
    return any(f.rule_id == "GRD-019" for f in result.findings)


@pytest.mark.parametrize("command", [
    "{ echo x; } > " + E + "/repair2b-live.json",
    "curl -s http://x | tee " + E + "/probe.json",
    "curl -s http://x | tee -a " + E + "/probe.json",
    "python - <<EOF > " + E + "/x.json",
    "Get-Content a | Out-File " + E + "/x.json",
    "echo '{}' >> " + E + "\\smoke.json",
])
def test_hand_written_record_is_refused(command):
    assert _grd019(guard.check_shell(command))


@pytest.mark.parametrize("command", [
    "crewline run --repo . --out " + E + "/a.json -- ls > " + E + "/cand-run.out 2>&1",
    "crewline gates refresh --json > " + E + "/gates.json",
    "python -m crewline status --json | tee " + E + "/st.json",
    "cat " + E + "/system-tests.json | head",
    "jq . " + E + "/system-tests.json > /tmp/x.json",
    "cp target/cucumber.json " + E + "/reports/suite/cucumber.json",
    "mvn test > " + E + "/reports/suite/report.json",
])
def test_crewline_writes_and_reads_pass(command):
    assert not _grd019(guard.check_shell(command))


def test_write_tool_on_a_record_is_refused():
    res = guard.check_write(E + "/repair2b-smoke.json")
    assert _grd019(res)
    assert any("crewline run" in (f.remediation or "") for f in res.findings)


def test_write_tool_on_a_kept_report_or_packet_is_not_grd019():
    assert not _grd019(guard.check_write(E + "/reports/suite/report.json"))
    assert not _grd019(guard.check_write(".crewline-work/tasks/MOSIP-45835/packets/DESIGN.md"))
