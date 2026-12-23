"""B221: writing the person's batch lines with echo/printf is not a decision; running them still is."""
from adlc.guard import person_decision as pd


def test_echoing_batch_lines_into_a_file_is_not_a_decision():
    assert pd('{ echo "adlc approval add --id R --for test_change"; echo "adlc approval add --id R"; } > f.txt') == ""
    assert pd("printf '%s\\n' 'adlc approval add --id R' > f.txt") == ""


def test_running_the_lines_is_still_a_decision():
    assert pd("echo x; adlc approval add --id R --for plan --approver a") == "approval add"
    assert pd('echo "$(adlc approval add --id R)"') == "approval add"
    assert pd('echo "adlc approval add --id R" | bash') == "approval add"
    assert pd("eval 'adlc approval add --id R'") == "approval add"
    assert pd("adlc approval batch --id R --lines f --sha256 abc") == "approval batch"
