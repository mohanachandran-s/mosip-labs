"""B192: the guard read hyphens inside a path as rm options.

SYNCDATA-INTO-ADMIN batch B1: `git rm admin/kernel-syncdata-service/src/main/java/META-INF/MANIFEST.MF` was refused as
`rm -rf` (`-service` held an r, `-inf` an f), and the subagent went around it with a wildcard pathspec. Batch B2:
`git rm -f .../admin-service/.../SyncDataConfig.java` was refused the same way, and the person had to delete the file by
hand. A real recursive forced rm must still be refused.
"""
import pytest

from adlc import guard


@pytest.mark.parametrize("cmd", [
    "git rm admin/kernel-syncdata-service/src/main/java/META-INF/MANIFEST.MF",
    "git rm -f admin/admin-service/src/main/java/io/mosip/kernel/syncdata/config/SyncDataConfig.java",
    "git -C repo rm -r -f admin/kernel-syncdata-service",
    "rm admin-service/target-info.txt",
])
def test_git_rm_and_hyphenated_paths_are_not_rm_rf(cmd):
    assert guard.classify_shell(cmd) != "deny_rm"


@pytest.mark.parametrize("cmd", [
    "rm -rf src", "rm -r -f build", "rm -fR x", "sudo rm -Rf /x", "cd a && rm -rf src",
    "rm --recursive --force src", "find . | xargs rm -rf", 'bash -c "rm -rf src"', "Remove-Item -Recurse -Force src",
])
def test_a_real_recursive_force_rm_is_still_refused(cmd):
    assert guard.classify_shell(cmd) == "deny_rm"
