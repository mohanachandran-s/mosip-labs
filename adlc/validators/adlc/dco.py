"""DCO sign-off check over a commit range (Plan §23.2). Reads git; never trusts a commit-message claim
made by the model.

  DCO-001  commit has no `Signed-off-by:` trailer                     BLOCK
  DCO-002  no sign-off matches the commit author's email               BLOCK
  DCO-003  commit carries a `Co-authored-by:` trailer                  BLOCK
           (an ADLC Framework commit names only its human author; the tool is not a co-author)
  DCO-004  the PR also carries commits below the task's base that GitHub's DCO check will read; the ones without a
           matching sign-off are counted per author                    WARN
  DCO-006  an explicit --range leaves out task commits, so the result is not recorded on the manifest   WARN

GitHub's DCO app reads the whole PR (upstream base branch..HEAD); the gate reads the task's own commits (task base..HEAD).
On admin-services#1398 the gate passed, GitHub's check did not, and nothing said the two ranges differ. `inherited`
reports the difference. More than LISTED offending commits of one rule are reported once, per author: 1,538 commits
gave 1,129 findings, and the agent wrote its own `git log` loop (one process per commit, over 120 s) to count them.
"""
from __future__ import annotations

import re
import subprocess
from collections import Counter

from .result import BLOCK, INFO, WARN, Result

SOB = re.compile(r"^Signed-off-by:\s*(.+?)\s*<([^>]+)>\s*$", re.M)
COAUTHOR = re.compile(r"^Co-authored-by:", re.M | re.I)
LISTED = 10
AUTHORS = 8
FIX_SIGN = "git commit --amend -s (or git rebase --signoff) before the PR gate"
FIX_COAUTHOR = "remove the trailer: git commit --amend (last commit) or reword it before the PR gate"


def _git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def _commits(repo: str, *rev: str) -> list[tuple[str, str, str, str]]:
    """(sha, author, email, body) of every non-merge commit, from one git call."""
    out = _git(repo, "log", "--no-merges", "--format=%H%x1f%an%x1f%ae%x1f%B%x1e", *rev)
    rows = [c.strip("\n") for c in out.split("\x1e") if c.strip()]
    return [tuple(c.split("\x1f", 3)) for c in rows]


def _sign_off(email: str, body: str) -> str:
    """The rule a commit's sign-off breaks, or ""."""
    signers = SOB.findall(body)
    if not signers:
        return "DCO-001"
    return "" if email.lower() in {e.lower() for _, e in signers} else "DCO-002"


def _by_author(rows: list[tuple[str, str]]) -> str:
    """`Name 12, Other 3; +4 more author(s)` for (sha, author) rows, most commits first."""
    counts = Counter(name for _, name in rows).most_common()
    more = f"; +{len(counts) - AUTHORS} more author(s)" if len(counts) > AUTHORS else ""
    return ", ".join(f"{name} {n}" for name, n in counts[:AUTHORS]) + more


def run(repo: str, rev_range: str) -> Result:
    res = Result("dco", inputs={"repo": repo, "range": rev_range})
    try:
        commits = _commits(repo, rev_range)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        return Result.not_run("dco", f"git log failed for {rev_range}: {getattr(e, 'stderr', e)}")
    text = {"DCO-001": "has no Signed-off-by trailer", "DCO-002": "sign-off does not match its author",
            "DCO-003": "has a Co-authored-by trailer"}
    fix = {"DCO-001": FIX_SIGN, "DCO-003": FIX_COAUTHOR}
    broken: list[tuple[str, str, str, str]] = []
    for sha, name, email, body in commits:
        rule = _sign_off(email, body)
        if rule:
            broken.append((rule, sha, name, email))
        if COAUTHOR.search(body):
            broken.append(("DCO-003", sha, name, email))
    many = {rule for rule, n in Counter(b[0] for b in broken).items() if n > LISTED}
    for rule, sha, name, email in broken:
        if rule in many:
            continue
        detail = f"{sha[:10]} sign-off does not match author <{email}>" if rule == "DCO-002" else f"{sha[:10]} {text[rule]}"
        res.add(rule, BLOCK, detail, evidence=sha, remediation=fix.get(rule, ""))
    for rule in sorted(many):
        rows = [(sha, name) for r, sha, name, _ in broken if r == rule]
        res.add(rule, BLOCK, f"{len(rows)} commits, each {text[rule]}. By author: {_by_author(rows)}. "
                             f"Newest: {', '.join(sha[:10] for sha, _ in rows[:5])}",
                evidence="\n".join(sha for sha, _ in rows), remediation=fix.get(rule, ""))
    if not commits:
        res.add("DCO-000", INFO, f"no commits in {rev_range}")
    res.inputs["commits"] = len(commits)
    return res.finish()


def inherited(repo: str, upstream: str, base: str, res: Result) -> None:
    """DCO-004: what GitHub's DCO check reads beyond the task's own commits. A WARN: the task did not write them, and
    adding a sign-off for another author would be a false statement."""
    try:
        rows = _commits(repo, base, f"^{upstream}")
        me = _git(repo, "var", "GIT_AUTHOR_IDENT")
    except (subprocess.CalledProcessError, FileNotFoundError):
        return                                     # the upstream ref is not fetched here; branch_scope reports that
    bad = [(sha, name, email) for sha, name, email, body in rows if _sign_off(email, body)]
    if not bad:
        return
    found = re.search(r"<([^>]*)>", me)
    mine = [sha[:10] for sha, _, email in bad if found and email.lower() == found.group(1).lower()]
    res.add("DCO-004", WARN, f"the PR also carries {len(rows)} commit(s) below the task base, and {len(bad)} of them have no "
            f"sign-off by their author: {_by_author([(sha, name) for sha, name, _ in bad])}."
            + (f" Yours: {', '.join(mine[:5])}{f' (+{len(mine) - 5} more)' if len(mine) > 5 else ''}." if mine else "")
            + " GitHub's DCO check reads them too: do not sign for other authors; a maintainer sets the check to pass")


def for_repo(repo: str, base: str, upstream: str = "") -> Result:
    """The dco gate: the task's own commits decide it; the rest of the PR is a warning."""
    res = run(repo, f"{base}..HEAD")
    if upstream and res.status != "NOT_RUN":
        inherited(repo, upstream, base, res)
        res.summary = ""
        res.finish()
    return res


def covers(repo: str, rev_range: str, base: str) -> bool:
    """False when `rev_range` leaves out a commit of base..HEAD: `origin/<branch>..HEAD` passed on an empty range."""
    try:
        wanted = set(_git(repo, "rev-list", "--no-merges", f"{base}..HEAD").split())
        return wanted <= set(_git(repo, "rev-list", "--no-merges", rev_range).split())
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False
