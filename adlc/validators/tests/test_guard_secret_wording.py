"""B195: GRD-002 'printing a secret' refused report prose and scripts that print nothing secret.

Seen in SYNCDATA-INTO-ADMIN: implementation review 11 could not save its report (twice), because its text said
"The public default of the callback secret: value not read."; earlier a smoke script written by heredoc was refused
for `curl -b "Authorization=$T"`. A real value in a command, or a setting line in written text, is still refused.
"""
import pytest

from adlc.guard import hard_stop


def refused(cmd: str) -> bool:
    res = hard_stop(cmd)
    return res is not None and any(f.rule_id == "GRD-002" for f in res.findings)


REVIEW_REPORT = """cd .adlc-work/tasks/T/reviews
echo '[]' > implementation-review-11-findings.json
cat > implementation-review-11.md <<'E'
# Implementation review 11

Not checked:
- The public default of the callback secret: value not read.
- Token audience: the guard reads `mosip.syncdata.auth.allowed-audiences`.
- Authorization: the 401 cases still run.
E
"""

SMOKE_SCRIPT = """cat > s.sh <<'EOF'
T=$(tok admin)
curl -s -b "Authorization=$T" http://localhost:8098/v1/syncdata/configs
EOF
"""


@pytest.mark.parametrize("cmd", [
    REVIEW_REPORT,
    SMOKE_SCRIPT,
    'curl -H "Authorization: Bearer $TOKEN" http://localhost:8098/v1/admin/roles',
    "curl -b \"Authorization=$(cat token.txt)\" http://localhost:8098/x",
    "grep -n 'password=' admin/local-dev-setup/README.md",
    "echo 'password=<from your vault>'",
    "printf 'token: ***\\n'",
])
def test_text_and_variables_are_not_a_printed_secret(cmd):
    assert not refused(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "echo password=hunter2",
    """echo '{"password": "hunter2"}'""",
    'curl -H "Authorization: Bearer eyJhbGciOi" http://x',
    "cat > app.properties <<'E'\ndb.password=hunter2\nE\n",
    "cat > values.yaml <<'E'\nauth:\n  - token: abc123\nE\n",
    "tee .env <<'E'\nexport API_KEY=sk-live-1\nE\n",
])
def test_a_literal_secret_is_still_refused(cmd):
    assert refused(cmd), cmd
