"""adlc - deterministic validators for the ADLC Framework.

Workflow
  python -m adlc discover      --repo <module repo> --module <name> [--out <dir>] [--force]   # module onboarding
  python -m adlc manifest     <task-manifest.json> [--to <STATE> [--apply [--walk] --note <text>]]
  python -m adlc tools         [--only <capability>]
  python -m adlc pack          [--list | --set <id>]          # product pack (default mosip)
Development (any repository)
  python -m adlc run           --repo <dir> --out <record.json> [--report <path>] [--cwd <dir>] -- <command...>
  python -m adlc clip          --file <log|-> [--max-chars N]     # digest a log; never load the raw file
  python -m adlc evidence      --record <record.json> --repo <dir>
  python -m adlc change-scope  --repo <dir> --base <ref> --manifest <task-manifest.json>
  python -m adlc test-integrity --repo <dir> --base <ref> [--approvals <yaml>] [--strict]
  python -m adlc migration     --repo <dir> --base <ref>
  python -m adlc trace         <task-manifest.json>
  python -m adlc coding-standards --repo <dir> --base <ref> --manifest <m> [--evidence <record.json>]... [--changed-lines]
  python -m adlc robustness      --repo <dir> --base <ref> --manifest <m>
  python -m adlc requirement-clarity --manifest <task-manifest.json>
  python -m adlc integration-disposition --manifest <task-manifest.json>
  python -m adlc dependencies-merged --manifest <task-manifest.json>
  python -m adlc requirement-fit --repo <dir> --base <ref> --manifest <m>
  python -m adlc branch-env        --manifest <m>
  python -m adlc defect-reports    --manifest <m>
  python -m adlc adapter-check     --platform cursor|claude|generic --target <workspace> [--sync]
  python -m adlc evals             [--run] [--pack frozen]
  python -m adlc cold-start        # new-machine kit (frozen pack, adapters, synthetic --apply)
  python -m adlc skill-surface     # harness load, rule-id overlap, instruction scan, skill lift (lift does not gate)
  python -m adlc manifest      <m> --next                   # every legal move, each precondition with its state
  python -m adlc status        [<id>]                       # state, repair attempts left, legal moves, open approvals
  python -m adlc ui            [--port 8765]                # optional screen; Cursor and Claude do not need it
  python -m adlc review record --review <name> --result <PASS|PASS_WITH_LIMITATIONS|FINDINGS|WAIVED> --reviewer <ctx> [--id <id>]
  python -m adlc approval add  --for <action> --approver <person> --reason <r> --scope <s> [--exception --gate <g>] [--follow-up <key>]
  python -m adlc decide --file <decision.yaml> [--apply] [--id <id>]   # one decision: preview, then all or nothing
  python -m adlc limitation add --lim <KL-id> [--text <t>] [--ref <file:line>] [--follow-up <key> | --no-follow-up <reason>] [--by <person>]
  python -m adlc ci-coverage   --manifest <m>               # test suites this task ran that no CI workflow runs
  python -m adlc resume        [<id>]                       # generate HANDOVER.md from the manifest; make the task active
  python -m adlc gates refresh [--id <id>] [--state <S> | --all] [--rerun]   # re-run and re-record gates a command decides
  python -m adlc queue            add --jira <url-or-key> [--jira ...] [--repo <clone>] [--base <ref>] [--fast]
                                   | status | next | pr --url <pull-request-url> | note | park | resume
  python -m adlc task              list | status --id <id> | resume --id <id> | new --type <type> --id <id>
                                       | activate --id <id> | deactivate | worktree --id <id> [--base <ref> --branch <name>]
                                       | export --id <id> --out <dir-or-zip> | import --from <dir-or-zip> [--id <id>]
  python -m adlc diff-coverage --repo <dir> --base <ref> --jacoco <jacoco.xml|dir> [--threshold 80]
  python -m adlc usage         --manifest <m> (--mark "<step>" | --transcript <session.jsonl> [--out <json>])
  python -m adlc regression    --baseline <report|surefire dir> --candidate <report|surefire dir> [--allow-fail <id>]
Git / PR
  python -m adlc secrets       <path>... [--base-dir <dir>] [--no-gitleaks] [--allowlist <secrets-allow.txt>]
  python -m adlc dco           --manifest <m> | --repo <dir> --range <base>..<head>
  python -m adlc branch        --repo <dir> --upstream upstream/<branch> --base <sha> (--story <KEY> | --manifest <m>) [--allow <sha>] [--upstream-repo o/r --pr-repo o/r --pr-base <b>]
  python -m adlc version       [--repo <git root> --base <ref>]   (shipped changes must raise the plugin version)
  python -m adlc guard         --shell "<cmd>" | --write <path> [--manifest <m>] [--cwd <dir>]
                                    (platform hooks call this so commit/push/PR cannot skip the gates)
SDET (API TestRig — MOSIP pack; NOT_RUN when sdet.testrig/coverage_cli is false)
  python -m adlc testcase      --module-root <api-test> [--profile <yaml>] [--base <ref>] [--scope all|changed]
                                    (profile default: <module repo>/.adlc/qa/profile.yaml)
  python -m adlc expected-diff --module-root <api-test> --profile <yaml> --base <ref> [--approvals <yaml>]
  python -m adlc scope         --module-root <api-test> --profile <yaml> --ref <last fully-regressed commit>
  python -m adlc coverage      --commons-dir <dir> --module-root <api-test> --module-code <CODE> [--offline] [--action check|init|sync] [--manifest <m>]

Exit code 0 PASS, 1 FAIL, 2 NOT_RUN. Add --json for machine-readable output.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import workspace
from . import (adapter_check, branch, branch_env, change_scope, clip, coding_standards, cold_start, coverage, dco, defect_reports, diff_coverage, discover, evals_run, evidence, expected_diff, guard, integration, manifest, migration, pack, regression, requirement_clarity, requirement_fit, robustness, scope,
               secrets_scan, skill_surface, task, test_integrity, testcase, tools, traceability, usage)
from .apitestrig import Module, load_profile
from .result import BLOCK, EXIT, INFO, Result


def _analysis_out(res: Result, out: str | None) -> Result:
    """config-merge / beans / mocks --out: keep the result as task evidence (CON-002)."""
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(res.to_json(), encoding="utf-8")
    return res


def module_profile(module_root: str, profile: str | None) -> str:
    """The module's own profile unless one is given: <repo top>/.adlc/qa/profile.yaml."""
    if profile:
        return profile
    import subprocess
    top = subprocess.run(["git", "-C", module_root, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                         encoding="utf-8").stdout.strip()
    ctx = workspace.context_dir(top or module_root) or Path(top or module_root) / ".adlc"
    path = ctx / "qa" / "profile.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found: onboard the module (module-onboarding) or pass --profile")
    return str(path)


def token_count(text: str) -> int:
    """I111: a token count as an integer or with a K/M/G suffix (`75M`, `1.5G`, `250k`), as people write budgets."""
    raw = str(text).strip().replace("_", "").replace(",", "")
    scale = {"k": 1_000, "m": 1_000_000, "g": 1_000_000_000}.get(raw[-1:].lower(), 1)
    try:
        value = float(raw[:-1] if scale > 1 else raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a token count: write 140000000, 140M or 1.5G") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive token count")
    return int(round(value * scale))


def task_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--id", dest="task_id", help="default: the active task"); p.add_argument("--manifest")


def _task_manifest(manifest_path: str | None, task_id: str | None) -> str:
    if manifest_path:
        return manifest_path
    if task_id:
        path = task.tasks_root() / task_id / "task-manifest.json"
        return str(path) if path.is_file() else ""
    return str(workspace.active_manifest()[0] or "")


def _latest_manifest() -> str:
    """The most recently changed task, open or closed (status right after DONE)."""
    root = task.tasks_root()
    found = [(p.stat().st_mtime, p) for p in root.glob("*/task-manifest.json")] if root.is_dir() else []
    return str(max(found)[1]) if found else ""


def _cheatsheet(ap: argparse.ArgumentParser) -> str:
    lines = []
    for group in ap._subparsers._group_actions:
        for name, parser in sorted(group.choices.items()):
            required = [opt.option_strings[0] for opt in parser._actions
                        if getattr(opt, "required", False) and opt.option_strings]
            lines.append(f"{name} " + " ".join(required) if required else name)
    return "\n".join(lines)


def _scope_repo(repos: list, requested: str) -> dict:
    """The repository entry for an explicit path or name, else the first entry that has a path."""
    rows = [r for r in repos if isinstance(r, dict)]
    if requested:
        want = str(requested).replace("\\", "/")
        for row in rows:
            path = str(row.get("path") or "").replace("\\", "/")
            if path == want or row.get("name") == requested or path.endswith("/" + want):
                return row
        return {}
    return next((row for row in rows if row.get("path")), {})


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from . import version as _version
    _stale = _version.stale_install()
    _version.register()
    if _stale and _version.say_once(_stale):  # I178: not on every call of a task
        print(_stale, file=sys.stderr)
    command: list[str] = []
    if "--" in argv:                          # `run ... -- <command>`: everything after -- is the command
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(prog="adlc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def module_args(p):
        p.add_argument("--module-root", required=True)
        p.add_argument("--profile", help="default: <module repo>/.adlc/qa/profile.yaml")

    def repo_base(p):
        p.add_argument("--repo", required=True)
        p.add_argument("--base", required=True)

    p = sub.add_parser("testcase"); module_args(p)
    p.add_argument("--base"); p.add_argument("--scope", choices=["all", "changed"])
    p = sub.add_parser("expected-diff"); module_args(p)
    p.add_argument("--base", required=True); p.add_argument("--approvals")
    p = sub.add_parser("secrets")
    p.add_argument("paths", nargs="+"); p.add_argument("--base-dir", default="."); p.add_argument("--no-gitleaks", action="store_true")
    p.add_argument("--allowlist", help="task allow-list (path or sha256 per line), beside .adlc/secrets-allow.txt")
    p = sub.add_parser("dco")
    p.add_argument("--repo", default="", help="default: scope.repositories[].path on --manifest")
    p.add_argument("--range", default="", help="default: the task base..HEAD from --manifest")
    p.add_argument("--manifest", help="read the repository, base and upstream branch; the dco result is written onto it")
    p.add_argument("--upstream", default="", help="the PR's base branch, e.g. upstream/develop: also count what GitHub's "
                                                  "DCO check reads below the task base (DCO-004)")
    p = sub.add_parser("coverage")
    p.add_argument("--commons-dir", help="compile CoverageCli from this checkout")
    p.add_argument("--commons-jar", help="run this built jar instead of compiling; its sha256 is recorded")
    p.add_argument("--module-root", required=True)
    p.add_argument("--module-code", required=True); p.add_argument("--offline", action="store_true")
    p.add_argument("--action", choices=["check", "init", "sync"], default="check",
                   help="check (gate), init (create the matrix) or sync (update it); init only after the user chose it")
    p.add_argument("--manifest", help="init: the task manifest holding the user's coverage_decision approval")
    p = sub.add_parser("branch")
    p.add_argument("--repo", help="default: scope.repositories[].path on --manifest")
    p.add_argument("--upstream", help="e.g. upstream/develop; default: the manifest repository's remote and base branch")
    p.add_argument("--base", help="default: scope.base_commit, else the repository baseline on --manifest")
    p.add_argument("--story", action="append", default=[], help="task key(s): Jira PROJ-1, GitHub #N or owner/repo#N")
    p.add_argument("--manifest", help="read tracker.key + requirements.story_keys"); p.add_argument("--allow", action="append", default=[])
    p.add_argument("--upstream-repo"); p.add_argument("--pr-repo"); p.add_argument("--pr-base")
    p = sub.add_parser("tools"); p.add_argument("--only", action="append", default=[])
    p.add_argument("--task-type", dest="tools_task_type", help="probe only what this task type needs (default: active task's)")
    p = sub.add_parser("probe", help="probe: run read-only checks; a non-zero exit is a warning")
    p.add_argument("--command", action="append", default=[], help="repeat for each check")
    p = sub.add_parser("models", help="show or set the model for each state before a run (.adlc/models.yaml)")
    p.add_argument("models_action", nargs="?", choices=["show", "set"], default="show")
    p.add_argument("--state", dest="model_state")
    p.add_argument("--model", dest="model_id")
    p.add_argument("--repo", dest="models_repo", help="module checkout; default is the current directory")
    p = sub.add_parser("pack")
    p.add_argument("--list", action="store_true", help="list pack ids")
    p.add_argument("--set", dest="set_pack", help="write packs/ACTIVE (committed default is mosip)")
    p = sub.add_parser("scope"); module_args(p)
    p.add_argument("--ref", required=True, help="last commit that passed a full regression")
    p = sub.add_parser("regression")
    p.add_argument("--baseline", required=True, help="TestRig full-report / surefire dir of the base run")
    p.add_argument("--candidate", required=True, help="same, for the branch run")
    p.add_argument("--allow-fail", action="append", default=[], help="test id with an attributed gate exception")
    p.add_argument("--out", help="also write the result JSON here (evidence/full-regression[-<suite>].json, REG-007)")
    p.add_argument("--baseline-from-user", dest="baseline_from_user", action="store_true",
                   help="--baseline is a run the user already has (same env); saves the base run (REG-010)")
    p.add_argument("--approver", dest="reg_approver", help="with --baseline-from-user: who supplied the base report")
    p.add_argument("--max-age-days", dest="max_age_days", type=float, default=14)
    p.add_argument("--manifest", dest="reg_manifest",
                   help="honour the task's regression deferrals (regression-decision --defer) as approved")
    p = sub.add_parser("review-guide", help="group a change's files as moved / moved and edited / new / edited / "
                       "deleted by content, with a why line per source file, for the PR (I145)")
    p.add_argument("--repo", required=True)
    p.add_argument("--base", required=True, help="the PR's base (e.g. upstream/<branch> or the task's base_commit)")
    p.add_argument("--out", dest="rvg_out", help="where to write the markdown guide (e.g. <task>/packets/reviewer-guide.md)")
    p.add_argument("--why", dest="rvg_why", help="YAML/JSON map path: why it exists / what breaks without it")
    p = sub.add_parser("creds", help="merge the user's env values into a worktree config for a run (keys only), and restore it")
    p.add_argument("creds_action", choices=["merge", "restore"])
    p.add_argument("--from", dest="creds_from", help="for merge: the values file (key=value or key: value); with no "
                   "--from and no --from-tracked, <ADLC_HOME>/creds/<repository>.properties")
    p.add_argument("--from-tracked", dest="creds_tracked",
                   help="for merge: a file the repository commits (e.g. the local stack's docker-compose.yml)")
    p.add_argument("--key", dest="creds_keys", action="append", default=[],
                   help="with --from-tracked: SRC or SRC=DEST, the key to take and the name to write (repeat)")
    p.add_argument("--into", dest="creds_into", action="append", default=[], required=True,
                   help="the worktree's config file (repeat for base and branch, and for every rig of the run)")
    p.add_argument("--save", dest="creds_save", action="store_true",
                   help="for merge --from: keep the file as the person's file for this repository, so later merges "
                        "take no source (I162)")
    p = sub.add_parser("regression-decision", help="the user's one decision on the full regression: waive, fix, or defer to a bug")
    p.add_argument("--manifest", required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--waive", dest="rgd_mode", action="store_const", const="waive",
                      help="skip the full regression (no code change, or the user's explicit waiver)")
    mode.add_argument("--fix", dest="rgd_mode", action="store_const", const="fix", help="approve fixing the new breaks")
    mode.add_argument("--defer", dest="rgd_mode", action="store_const", const="defer",
                      help="raise a bug and defer every new break in --record with one approval")
    p.add_argument("--approver", help="the person who decided (never an agent)")
    p.add_argument("--reason")
    p.add_argument("--repo", dest="rgd_repo", help="for --waive: check the diff (no code change)")
    p.add_argument("--base", dest="rgd_base", help="for --waive: the base ref of the diff")
    p.add_argument("--bug", help="for --defer: the Jira key / GitHub issue already raised")
    p.add_argument("--record", help="for --defer: evidence/full-regression*.json with the new breaks")
    p.add_argument("--class", dest="rgd_class", default="APPLICATION", help="for --defer: defect class (not CODE_UNDER_CHANGE)")
    p.add_argument("--follow-up", dest="rgd_follow_up", help="for --waive: ticket that closes what was waived")
    p = sub.add_parser("compatibility", help="write evidence/compatibility.json from a base ref")
    p.add_argument("--repo", required=True); p.add_argument("--ref", required=True); p.add_argument("--out", required=True)
    p.add_argument("--retired", action="append", default=[])
    p = sub.add_parser("config-merge", help="keys whose effective value changed, each needing a decision")
    p.add_argument("--old", dest="old_config", action="append", required=True)
    p.add_argument("--merged", required=True)
    p.add_argument("--decision", dest="merge_decision", action="append", default=[])
    p.add_argument("--out", dest="analysis_out", help="also write the result JSON here (evidence/config-merge.json, CON-002)")
    p = sub.add_parser("beans", help="compare which bean each injection point resolves to")
    p.add_argument("--old", dest="old_tree", required=True)
    p.add_argument("--merged", dest="merged_tree", required=True)
    p.add_argument("--decision", dest="bean_decision", action="append", default=[],
                   help="<Type> or <Type>=<reason>: an injected type whose new provider the person decided is right (repeatable)")
    p.add_argument("--out", dest="analysis_out", help="also write the result JSON here (evidence/beans.json, CON-002)")
    p = sub.add_parser("mocks", help="Keycloak mock checklist and a source citation on each mapping")
    p.add_argument("--repo", required=True)
    p.add_argument("--out", dest="analysis_out", help="also write the result JSON here (evidence/mocks.json)")
    p = sub.add_parser("split", help="flag a request that mixes task types")
    p.add_argument("--text", dest="split_text")
    p.add_argument("--file", dest="split_file")
    p = sub.add_parser("deps", help="deps source: copy a sources jar out of ~/.m2; deps compare: new HIGH/CRITICAL "
                                     "findings in a branch scanner report against the base report")
    p.add_argument("action", choices=["source", "compare"])
    p.add_argument("gav", nargs="?")
    p.add_argument("--out")
    p.add_argument("--base", dest="deps_base", help="compare: base scanner JSON (Trivy, OWASP dependency-check, osv-scanner)")
    p.add_argument("--branch", dest="deps_branch", help="compare: branch scanner JSON from the same scanner")
    p.add_argument("--severity", dest="deps_severity", default="HIGH,CRITICAL")
    p = sub.add_parser("local-dev", help="scaffold local-dev-setup so the module suite can run locally")
    p.add_argument("--dest", required=True)
    p = sub.add_parser("practice", help="generic checks: smoke tags, URL paths, auth status, packaged secrets, actuator exposure")
    p.add_argument("--repo", required=True)
    p.add_argument("--manifest", help="decisions in this manifest waive an end-of-life pin")
    p = sub.add_parser("http-contract", help="advice order and authorizedRoles keys in the test config")
    p.add_argument("--repo", required=True)
    p.add_argument("--evidence")
    p = sub.add_parser("oracle", help="oracle endpoints: mappings from a base ref, not the working tree")
    p.add_argument("action", choices=["endpoints"])
    p.add_argument("--repo", required=True)
    p.add_argument("--ref", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("report", help="report check: a capability claim needs a run record")
    p.add_argument("action", choices=["check"])
    p.add_argument("--file", dest="report_file", required=True)
    p = sub.add_parser("show", help="show one run record: exit code and PASS/FAIL lines")
    p.add_argument("record")
    p = sub.add_parser("run")
    p.add_argument("--repo", required=True); p.add_argument("--out", required=True)
    p.add_argument("--report"); p.add_argument("--cwd")
    p.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                   help="set for this run only, e.g. JAVA_HOME=<jdk> (its bin/ leads PATH); the record keeps the names")
    p.add_argument("--timeout", type=float, metavar="MINUTES", help="stop the run after this many minutes (EVD-005)")
    p.add_argument("--stall", type=float, metavar="MINUTES",
                   help="stop the run when its log has not grown for this many minutes (a hung build; EVD-005)")
    p.add_argument("--fail-on", dest="fail_on", metavar="REGEX",
                   help="stop as soon as the log matches, e.g. 'HTTP 401|NotAuthorizedException' for a TestRig login")
    p.add_argument("--role", choices=["baseline", "candidate"], help="baseline: a non-zero exit is INFO, and gates ignore the record")
    p.add_argument("--expect", dest="expects", action="append", default=[], metavar="STATUS",
                   help="an HTTP status the command asserts (repeat: --expect 401 --expect 403); the command must exit "
                        "non-zero when one differs (MAN-024 reads them, B219)")
    p.add_argument("--kind", choices=["build", "unit", "component", "system", "regression", "local-run", "smoke"],
                   help="which gate this record satisfies when the file name does not say so")
    p.add_argument("--switched", action="append", default=[], metavar="PATH",
                   help="a tracked file switched for the run and restored after it (a test gateway mapping): left out "
                        "of the tree digest; the record's check requires it back at its staged content as of the run's start (EVD-025)")
    p = sub.add_parser("observe", help="watcher session: digest a work session's transcript since the last mark, "
                                        "wait for it to go quiet, or print the command that opens the watcher")
    p.add_argument("obs_session", help="session id, or the transcript .jsonl")
    p.add_argument("--since", dest="obs_since", type=int, help="start at this transcript line (default: the mark)")
    p.add_argument("--no-mark", dest="obs_no_mark", action="store_true", help="do not move the mark")
    p.add_argument("--state", dest="obs_state", help="mark file (default ~/.adlc/observe/<session>.json)")
    p.add_argument("--width", dest="obs_width", type=int, default=1500)
    p.add_argument("--wait", dest="obs_wait", action="store_true", help="block until new turns have gone quiet")
    p.add_argument("--follow", dest="obs_follow", action="store_true", help="print a line at each quiet spell")
    p.add_argument("--quiet", dest="obs_quiet", type=float, default=90, help="seconds without a new turn")
    p.add_argument("--poll", dest="obs_poll", type=float, default=15)
    p.add_argument("--start", dest="obs_start", action="store_true", help="print the command that opens the watcher")
    p.add_argument("--scaffold", dest="obs_scaffold",
                   help="write a failing test for each rule id that appears twice in the transcript")
    p = sub.add_parser("run-bind", help="a PASS on a run gate must cite an adlc run record whose log hash matches")
    p.add_argument("--manifest", required=True)
    p = sub.add_parser("rehearse", help="a hard dependency with a contract must have a bound passing consumer run")
    p.add_argument("--manifest", required=True)
    p = sub.add_parser("service", help="start a background service and wait for its ready URL; health; stop; list")
    p.add_argument("svc_action", choices=["start", "health", "stop", "list"])
    p.add_argument("--name", dest="svc_name"); p.add_argument("--cwd", dest="svc_cwd")
    p.add_argument("--ready-url", dest="ready_url"); p.add_argument("--copy-from", dest="copy_from")
    p.add_argument("--ready-timeout", dest="ready_timeout", type=float, default=10.0, metavar="MINUTES")
    p.add_argument("--env", dest="svc_env", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--out", dest="svc_out")
    p = sub.add_parser("clip")
    p.add_argument("--file", help="log path, or - for stdin (omit when a command follows --)")
    p.add_argument("--max-chars", type=int, dest="max_chars")
    p = sub.add_parser("evidence")
    p.add_argument("--record", required=True); p.add_argument("--repo", required=True)
    p = sub.add_parser("change-scope")
    p.add_argument("--repo"); p.add_argument("--base")
    p.add_argument("--manifest", required=True)
    p = sub.add_parser("test-integrity"); repo_base(p)
    p.add_argument("--approvals"); p.add_argument("--strict", action="store_true")
    p.add_argument("--manifest", dest="ti_manifest", help="when this is a refactor, say that the gate runs strict")
    p = sub.add_parser("migration"); repo_base(p)
    p = sub.add_parser("trace"); p.add_argument("manifest")
    p = sub.add_parser("coding-standards"); repo_base(p); p.add_argument("--manifest", required=True)
    p.add_argument("--changed-lines", action="store_true", help="a checker failure counts only on lines this change touched")
    p.add_argument("--evidence", action="append", default=[], help="adlc run record for a checker (repeatable)")
    p = sub.add_parser("robustness"); repo_base(p); p.add_argument("--manifest", required=True)
    p.add_argument("--approvals", help="rule approvals (default: approvals.yaml beside the manifest)")
    p = sub.add_parser("requirement-clarity"); p.add_argument("--manifest", required=True)
    p = sub.add_parser("integration-disposition"); p.add_argument("--manifest", required=True)
    p = sub.add_parser("dependencies-merged"); p.add_argument("--manifest", required=True)
    p = sub.add_parser("requirement-fit"); repo_base(p); p.add_argument("--manifest", required=True)
    p = sub.add_parser("branch-env"); p.add_argument("--manifest", required=True)
    p = sub.add_parser("defect-reports"); p.add_argument("--manifest", required=True)
    p = sub.add_parser("adapter-check")
    p.add_argument("--platform", choices=["claude", "cursor", "generic"], required=True)
    p.add_argument("--target", required=True)
    p.add_argument("--sync", action="store_true", help="re-render from adapters/ then check")
    p = sub.add_parser("evals")
    p.add_argument("--run", dest="run_evals", action="store_true")
    p.add_argument("--pack", dest="eval_pack", choices=["frozen"], help="official 8-story pack + expected-outcomes/")
    sub.add_parser("cold-start")
    sub.add_parser("skill-surface", help="harness load, instruction overlap, instruction scan, skill lift")
    p = sub.add_parser("start", help="conductor: next --to for a task (not the crew)")
    p.add_argument("--id", dest="task_id", required=True)
    p.add_argument("--type", dest="task_type")
    p = sub.add_parser("task")
    p.add_argument("action", choices=["list", "status", "resume", "new", "start", "export", "import",
                                      "activate", "deactivate", "worktree", "close", "stop"])
    p.add_argument("--report", dest="task_report", help="for close: the final report file (final_report_ref)")
    p.add_argument("--id", dest="task_id")
    p.add_argument("--base", dest="task_base", help="for worktree: upstream ref to cut the branch from, e.g. upstream/develop")
    p.add_argument("--branch", dest="task_branch", help="for worktree: new branch name")
    p.add_argument("--type", dest="task_type", help="for `new`: feature, bug-fix, ...")
    p.add_argument("--repo", dest="task_repos", action="append", default=[],
                   help="for `new`: a clone the task changes (repeat; first = primary). Fills scope.repositories, "
                        "keeps the task in <first clone>/.adlc-work/tasks")
    p.add_argument("--out", dest="task_out", help="for export: directory or .zip")
    p.add_argument("--from", dest="task_from", help="for import: directory or .zip")
    p.add_argument("--tracker-url", dest="tracker_url", help="for new: link this ticket URL on the new manifest")
    p.add_argument("--from-jira", dest="from_jira", help="for new: Jira issue URL")
    p.add_argument("--no-ticket", dest="no_ticket", help="no longer accepted: every task needs a ticket")
    p.add_argument("--inherit", dest="inherit_from", help="for new: copy the base-branch and worktree approvals from this task id (nothing else)")
    p = sub.add_parser("queue", help="one Jira bug after another; the next starts when this pull request is recorded")
    p.add_argument("action", choices=["add", "status", "next", "pr", "note", "park", "resume"])
    p.add_argument("--jira", action="append", default=[], help="Jira key or /browse/ URL; repeat for the list")
    p.add_argument("--type", dest="queue_type", choices=["bug-fix", "bug-fix-fast"], default="bug-fix")
    p.add_argument("--fast", action="store_true", help="bug-fix-fast: the cause is already confirmed")
    p.add_argument("--repo", dest="task_repos", action="append", default=[])
    p.add_argument("--base", dest="task_base", help="upstream ref remembered for each bug's worktree")
    p.add_argument("--url", dest="pr_url", help="for pr: the pull request URL just opened")
    p.add_argument("--id", dest="task_id")
    p.add_argument("--reason", default="")
    p = sub.add_parser("slices", help="units, pace, workflow pin, rewind, and derived links")
    p.add_argument("action", choices=["plan", "reset", "next", "approve", "pace", "revise", "accept", "finding",
                                      "sensor", "links", "section", "rewind", "accept-workflow", "check"])
    p.add_argument("--manifest")
    p.add_argument("--units", help="U1,U2:U1,U3:U1+U2")
    p.add_argument("--id", dest="slice_id")
    p.add_argument("--mode", choices=["continue", "each"])
    p.add_argument("--text", default="")
    p.add_argument("--repo")
    p.add_argument("--base")
    p.add_argument("--packet")
    p.add_argument("--heading")
    p.add_argument("--to", dest="rewind_to")
    p.add_argument("--note", default="")
    p = sub.add_parser("status", help="state, repair attempts left, legal moves, open approvals")
    p.add_argument("status_task", nargs="?", help="task id or manifest path; default: the active task")
    task_arg(p)                           # B161: `status --id X` / `--manifest m` work like every other task command
    p = sub.add_parser("review", help="review record: write a review result without hand-editing the manifest")
    p.add_argument("action", choices=["record"]); task_arg(p)
    p.add_argument("--review", required=True,
                   help="implementation_review, fresh_context_review, security_review, design_readiness, plan_readiness, testcase_readiness")
    p.add_argument("--result", help="PASS, PASS_WITH_LIMITATIONS, PASS_CONDITIONAL, FINDINGS, WAIVED (security_review: NOT_APPLICABLE)")
    p.add_argument("--reviewer", help="context id of the reviewer")
    p.add_argument("--condition", help="with PASS_CONDITIONAL: what still had to be true")
    p.add_argument("--evidence", dest="review_evidence", help="with PASS_CONDITIONAL: file that shows the condition was met")
    p.add_argument("--findings", dest="findings_file", help="JSON list of {id, severity, path, status}")
    p = sub.add_parser("packet", help="packet submit: hash the specialist packet at hand-back")
    p.add_argument("action", choices=["submit"]); task_arg(p)
    p.add_argument("--state", dest="packet_state", required=True)
    p.add_argument("--agent", dest="packet_agent", required=True)
    p.add_argument("--context-id", dest="packet_context", required=True)
    p = sub.add_parser("comment-only", help="I185: is every changed file comments only against the task's base? "
                       "Then build, unit, component, full-regression and the fresh-context review pass by this check")
    task_arg(p)
    p = sub.add_parser("fresh-review", help="write packets/FRESH_CONTEXT_REVIEW.md from findings and the diff, not resolution prose")
    task_arg(p)
    p = sub.add_parser("refs", help="refs prefetch: save https pages under packets/refs for read-only specialists")
    p.add_argument("action", choices=["prefetch", "check"]); task_arg(p)
    p.add_argument("--url", dest="ref_url", action="append", default=[])
    p.add_argument("--path", dest="ref_path", action="append", default=[], help="for check: a reference path")
    p.add_argument("--upstream", help="for check: checkout used when a local path is missing")
    p = sub.add_parser("as-built", help="as-built record: name the current HEAD after the checkout moved")
    p.add_argument("action", choices=["record"]); task_arg(p)
    p = sub.add_parser("approval", help="approval add, request, list, or session")
    p.add_argument("action", choices=["add", "remove", "request", "list", "session", "batch"]); task_arg(p)
    p.add_argument("--for", dest="for_action", help="the action approved, e.g. commit_pr")
    p.add_argument("--rule", help="rule id to record in approvals.yaml, e.g. TIN-005")
    p.add_argument("--target", help="path or evidence the rule applies to; with --for test_change or --rule, several "
                                    "comma-separated: one record each, one command")
    p.add_argument("--lines", dest="batch_file", help="for batch: a file of approval add/remove lines the person read")
    p.add_argument("--sha256", dest="batch_sha", help="for batch: the first 12+ hex of the file's sha256, as shown")
    p.add_argument("--from", dest="batch_from", type=int, default=1, help="for batch: start at this line number")
    p.add_argument("--ac", help="with --rule: the acceptance criterion the decision belongs to (e.g. AC-3)")
    p.add_argument("--file", dest="approvals_file", help="approvals.yaml to update (default: <task>/approvals.yaml)")
    p.add_argument("--approver"); p.add_argument("--reason"); p.add_argument("--scope", default="")
    p.add_argument("--for-later", dest="for_later", action="store_true",
                   help="keep this allow for later actions on the same object until the task session resets")
    p.add_argument("--session", dest="session_id", help="for session: the new task session id")
    p.add_argument("--exception", action="store_true", help="a gate exception (with --gate)"); p.add_argument("--gate")
    p.add_argument("--for-repo", dest="for_repo", action="store_true",
                   help="with --exception --gate deterministic_validation --scope <paths> --follow-up: also covers later "
                        "tasks in this repository that change nothing under those paths (I159)")
    p.add_argument("--follow-up"); p.add_argument("--no-follow-up")
    p.add_argument("--human-evidence", help="kept for older calls; a subagent still cannot record an approval")
    p.add_argument("--targets", help="comma-separated finding ids the user named")
    p.add_argument("--gates", help="standing approval: comma-separated gates")
    p.add_argument("--expires", help="standing approval: ISO timestamp")
    p.add_argument("--budget-limit", type=token_count, metavar="TOKENS",
                   help="token_budget exception: the new per-task ceiling (tokens, the budget metric): 140000000, 140M, 1.5G")
    p = sub.add_parser("exclude", help="the person: add one pattern to the task repository's .git/info/exclude (I164)")
    p.add_argument("action", choices=["add"]); task_arg(p)
    p.add_argument("--pattern", dest="ex_pattern", required=True); p.add_argument("--approver"); p.add_argument("--reason")
    p = sub.add_parser("tracker", help="tracker link, state, preview, or waive --subtasks")
    p.add_argument("action", choices=["waive", "link", "preview", "state"]); task_arg(p)
    p.add_argument("--approver"); p.add_argument("--reason")
    p.add_argument("--scope", default="this task"); p.add_argument("--subtasks", action="store_true")
    p.add_argument("--key"); p.add_argument("--url")
    p.add_argument("--title", help="for link: the ticket's title")
    p.add_argument("--state", dest="tracker_state", choices=["open", "closed"],
                   help="for link and state: whether the ticket is open; a GitHub issue is read with gh")
    p.add_argument("--system", dest="tracker_system", choices=["github", "jira"],
                   help="for link: the tracker; derived from --url (github.com/.../issues/N, .../browse/KEY-1) when left out")
    p = sub.add_parser("budget", help="budget set: the person sets this task's usage limits (per_subagent, "
                                      "context_warn, packet_max_chars, ...) with a reason (I118)")
    p.add_argument("action", choices=["set", "estimate"]); task_arg(p)
    p.add_argument("--like", dest="bud_like", action="append", default=[], metavar="TASK",
                   help="estimate: size from these earlier tasks (default: the same task type)")
    p.add_argument("--scale", dest="bud_scale", type=float, default=1.0,
                   help="estimate: this plan's size against theirs, e.g. 0.2")
    p.add_argument("--hot-state", dest="bud_hot", action="append", default=[], metavar="STATE=N",
                   help="raise one state's cap (repeat); `budget estimate` prints these from earlier tasks (I158)")
    for key in ("per_state", "per_subagent", "context_warn", "context_warn_1m", "packet_max_chars", "wall_min"):
        p.add_argument("--" + key.replace("_", "-"), "--" + key, dest="bud_" + key, type=token_count, metavar="N")   # I176
    p.add_argument("--approver", dest="bud_approver"); p.add_argument("--reason", dest="bud_reason")
    p = sub.add_parser("wait", help="wait until a log matches --until or stops changing, without a child process (I112)")
    p.add_argument("--file", dest="wait_file", required=True)
    p.add_argument("--until", dest="wait_until", metavar="REGEX")
    p.add_argument("--timeout", dest="wait_timeout", type=float, default=600, metavar="SECONDS")
    p.add_argument("--quiet", dest="wait_quiet", type=float, metavar="SECONDS", help="return once the file is unchanged this long")
    p = sub.add_parser("ac", help="ac add, import, amend, remove or link: record acceptance criteria (amend/remove: "
                                  "the person restates or drops one; link: its tests and code, I117)")
    p.add_argument("action", choices=["add", "import", "amend", "remove", "link"]); task_arg(p)
    p.add_argument("--test", dest="ac_tests", action="append", default=[],
                   help="link: a test id (Class#method, or a rig case id with --kind system); repeat for more")
    p.add_argument("--kind", dest="ac_kind", choices=["unit", "component", "system"], default="unit",
                   help="link: test_ids (unit), component_test_ids or system_test_ids")
    p.add_argument("--code", dest="ac_code", action="append", default=[], help="link: a code_refs entry, path[:line]")
    p.add_argument("--by", dest="ac_by", help="amend/remove: the person who changed the criterion")
    p.add_argument("--reason", dest="ac_reason", help="amend/remove: why it changed")
    p.add_argument("--ac", dest="ac_id", help="criterion id, e.g. AC-1"); p.add_argument("--text", dest="ac_text")
    p.add_argument("--file", dest="ac_file", help="for import: a packet with AC-N: text lines")
    p.add_argument("--api", action="store_true"); p.add_argument("--nfr", action="store_true")
    p = sub.add_parser("paths", help="paths set: approved paths; paths base: the commit gates diff against")
    p.add_argument("action", choices=["set", "base"]); task_arg(p)
    p.add_argument("--path", dest="scope_path", action="append", default=[])
    p.add_argument("--commit", dest="base_commit")
    p.add_argument("--repo", dest="base_repo", help="paths base: the scope.repositories[] entry to set (B236)")
    p = sub.add_parser("test-plan", help="test-plan set: where system tests run (test_plan.environment / kind)")
    p.add_argument("action", choices=["set"]); task_arg(p)
    p.add_argument("--kind", dest="tp_kind", choices=["branch-deployed-env", "local-stack", "post-merge-deferred",
                                                       "local-test-rig"])
    p.add_argument("--environment", dest="tp_env")
    p.add_argument("--suite", dest="tp_suites", action="append", default=[])
    p.add_argument("--case", dest="tp_cases", action="append", default=[])
    p = sub.add_parser("decision", help="decision add or reopen: a user decision that must survive compaction")
    p.add_argument("action", choices=["add", "reopen"]); task_arg(p)
    p.add_argument("--key", dest="decision_key", required=True); p.add_argument("--value", dest="decision_value", required=True)
    p.add_argument("--by", dest="decision_by", required=True); p.add_argument("--source", dest="decision_source", default="user")
    p = sub.add_parser("batch", help="batch record: one implementation batch and the containers it started")
    p.add_argument("action", choices=["record"]); task_arg(p)
    p.add_argument("--batch", dest="batch_id", required=True, help="batch id, e.g. b1")
    p.add_argument("--status", dest="batch_status", required=True, choices=["running", "done", "stopped"])
    p.add_argument("--file", dest="batch_file", action="append", default=[])
    p.add_argument("--container", dest="batch_container", action="append", default=[])
    p.add_argument("--evidence", dest="batch_evidence", default="")
    p = sub.add_parser("triage", help="triage: classify the failure in FAILURE_TRIAGE (sets repair.classification)")
    task_arg(p)
    p.add_argument("--class", dest="triage_class", required=True,
                   help="AUTOMATION | CODE_UNDER_CHANGE | APPLICATION | TEST_DATA | ENVIRONMENT | SPECIFICATION | UNKNOWN | SECURITY")
    p.add_argument("--hypothesis", required=True, help="the root cause, in one or two sentences")
    p.add_argument("--evidence", action="append", default=[], help="a record or log that shows it (repeatable)")
    p.add_argument("--fingerprint", help="<test id>|<assertion or error code>|<HTTP status or exception type>")
    p = sub.add_parser("impl", help="impl record: implementation.robustness")
    p.add_argument("action", choices=["record"]); task_arg(p)
    p.add_argument("--reuse", required=True, help="file:line of the exception handler or error constant reused")
    p.add_argument("--notes", required=True, help="why this is not an extra round-trip or N+1")
    p = sub.add_parser("input-readiness", help="input-readiness: stamp the gate when the tracker is linked or waived")
    task_arg(p)
    p = sub.add_parser("quality-gate", help="quality-gate: stamp PASS when every required gate is PASS, N/A, or waived")
    task_arg(p)
    p = sub.add_parser("results", help="results import: copy TEST-*.xml into test_results")
    p.add_argument("action", choices=["import"]); task_arg(p)
    p.add_argument("--from", dest="results_from", required=True, help="a TEST-*.xml file or a directory of them")
    p = sub.add_parser("pr", help="pr record: read the PR (url, title, head, CI checks, open threads) from GitHub "
                                  "into the manifest; PR_CLOSEOUT -> FAILURE_TRIAGE needs it. pr story: write the section "
                                  "for reviewers that goes into the PR description")
    p.add_argument("action", choices=["record", "story"]); task_arg(p)
    p.add_argument("--pr", dest="pr_ref", help="for record: the PR URL, or its number with --repo")
    p.add_argument("--repo", dest="pr_gh_repo", help="owner/name, when --pr is a number")
    p.add_argument("--checkout", dest="pr_checkout", help="the local checkout, to warn when CI ran on another commit")
    p.add_argument("--out", dest="pr_out", help="for story: where to write it (default <task>/packets/pr-story.md)")
    p.add_argument("--why", dest="pr_why", help="for story: the review guide's --why file (default <task>/packets/reviewer-why.yaml)")
    p.add_argument("--repo-name", dest="pr_repo_name", help="for story: which of the task's repositories this PR is for")
    p = sub.add_parser("round", help="review round: collect one review's comments, close the round (the person), "
                                     "resolve each comment, or preview the steps and their typical minutes")
    p.add_argument("action", choices=["add", "agree", "drop", "defer", "list", "close", "resolve", "plan"]); task_arg(p)
    p.add_argument("--comment", dest="rr_id", help="comment id, e.g. C1 (add, resolve)")
    p.add_argument("--summary", dest="rr_summary"); p.add_argument("--class", dest="rr_class",
                   choices=["local", "code", "behaviour", "design"])
    p.add_argument("--source", dest="rr_source", default="", help="PR comment URL, or who gave it")
    p.add_argument("--file", dest="rr_files", action="append", default=[])
    p.add_argument("--approver", dest="rr_approver", help="close: the person who says the review is complete")
    p.add_argument("--reason", dest="rr_reason", default="")
    p.add_argument("--status", dest="rr_status", choices=["fixed", "replied"])
    p.add_argument("--note", dest="rr_note", default="", help="resolve: the commit, or the reply given")
    p.add_argument("--fix", dest="rr_fix", default="", help="agree: what will change, as agreed with the person")
    p.add_argument("--follow-up", dest="rr_follow_up", default="", help="defer: the task or ticket that takes the point")
    p.add_argument("--write", dest="rr_write", action="store_true", help="plan: draft packets/IMPLEMENTATION_PLAN.md")
    p.add_argument("--force", dest="rr_force", action="store_true", help="plan --write: replace an existing packet")
    p.add_argument("--why", dest="rr_why", default="", help="agree: why; drop: why it is not fixed")
    p.add_argument("--impact", dest="rr_impacts", action="append", default=[],
                   help="add/agree: another area the point touches (callers, tests, config, docs, the same pattern "
                        "in another module); repeat")
    p = sub.add_parser("upgrade", help="fast dependency upgrade: classify the change, write the plan's one approval "
                                       "batch, find a base run to reuse, or widen to the full path")
    p.add_argument("action", choices=["classify", "deps", "approve", "baseline", "widen"]); task_arg(p)
    p.add_argument("--target", dest="up_target", type=int, default=0, help="deps: the Java version the module moves to")
    p.add_argument("--module", dest="up_modules", action="append", default=[], help="deps: folder of the upgraded module "
                   "(repeat; default the whole repository)")
    p.add_argument("--approver", dest="up_approver", default="", help="approve: the person who will run the batch")
    p.add_argument("--base", dest="up_base", default="", help="approve: the upstream base branch, e.g. upstream/develop")
    p.add_argument("--reason", dest="up_reason", default="", help="widen: what the fast path could not cover")
    p = sub.add_parser("limitation", help="limitation add: a known limitation and its follow-up")
    p.add_argument("action", choices=["add"]); task_arg(p)
    p.add_argument("--lim", required=True, help="limitation id, e.g. KL-PYSDK-001"); p.add_argument("--text")
    p.add_argument("--ref", action="append", default=[]); p.add_argument("--follow-up"); p.add_argument("--no-follow-up")
    p.add_argument("--by", dest="lim_by", help="the person who accepted it (needed for a review PASS_WITH_LIMITATIONS)")
    p = sub.add_parser("decide", help="record one decision (limitations, decisions, exceptions, deferrals, approvals) "
                                      "from a YAML file: a preview first, then --apply records all or nothing")
    task_arg(p)
    p.add_argument("--file", dest="decision_file", required=True)
    p.add_argument("--apply", dest="decide_apply", action="store_true")
    p = sub.add_parser("ci-coverage", help="test suites this task ran that no CI workflow runs")
    p.add_argument("--manifest", required=True)
    p = sub.add_parser("resume", help="write and print the hand-over of a task from its manifest, and make it active")
    p.add_argument("task_id", nargs="?", help="default: the active task")
    p.add_argument("--all", dest="resume_all", action="store_true", help="hand-over for every open task; does not change which task is active")
    p = sub.add_parser("gates", help="gates refresh: re-run and re-record the gates a command decides")
    p.add_argument("action", choices=["refresh"])
    p.add_argument("--id", dest="task_id", help="default: the active task"); p.add_argument("--manifest")
    p.add_argument("--state", help="default: the task's current state")
    p.add_argument("--all", dest="every", action="store_true", help="every gate a command decides, on any state")
    p.add_argument("--rerun", action="store_true", help="run the recorded build/test commands again first (not system tests)")
    p.add_argument("--force", action="store_true", help="also re-check a gate that already passed on these same inputs")
    sub.add_parser("session-start", help="SessionStart hook (prints hook JSON)")
    sub.add_parser("hook", help="platform hook: adlc hook [--claude|--cursor] [--plugin] session|shell|write (stdin JSON)")
    sub.add_parser("cursor-rule", help="print the ADLC Framework rule for a module that uses .cursor/adlc.py")
    p = sub.add_parser("discover")
    p.add_argument("--repo", required=True); p.add_argument("--module", required=True)
    p.add_argument("--out"); p.add_argument("--force", action="store_true")
    p.add_argument("--base", help="the task's base branch: warn (DSC-012) when the checked-out tree is another commit")
    p = sub.add_parser("diff-coverage"); repo_base(p)
    p.add_argument("--jacoco", required=True, help="jacoco.xml or a directory searched for jacoco.xml")
    p.add_argument("--threshold", type=float, default=80.0); p.add_argument("--include", help="default: every changed source file that is not a test")
    p = sub.add_parser("usage")
    p.add_argument("--manifest", help="default: the active task"); p.add_argument("--mark", help="start a named step now")
    p.add_argument("--transcript", action="append", default=[]); p.add_argument("--out")
    p.add_argument("--ledger", action="store_true", help="sum usage.json under the tasks directory; no message text")
    p = sub.add_parser("housekeeping", help="handoff, findings with no later home, and usage.json")
    p.add_argument("--manifest")
    p.add_argument("--id", dest="task_id")
    p = sub.add_parser("ui", help="optional local screen; Cursor and Claude keep working without it")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="print the address without opening a browser")
    p.add_argument("--learn", action="store_true", help="open on the Learn tab")
    p.add_argument("--review", default="", metavar="PR_LINK",
                   help="a page for the person who reviews this pull request; needs gh, no task needed")
    p = sub.add_parser("learn", help="the lesson on this change, the person's level per module, and their questions")
    p.add_argument("learn_action", choices=["show", "check", "level", "answer"])
    p.add_argument("--manifest", help="default: the active task")
    p.add_argument("--level", dest="learn_level", choices=["new", "some", "well", "off"],
                   help="how well the person knows this module, as they said it; off = no lessons for it")
    p.add_argument("--question", help="for answer: the question's id")
    p.add_argument("--text", dest="learn_text", help="for answer: the answer, in simple words")
    p = sub.add_parser("version", help="print the ADLC Framework version; with --base, check that shipped changes raise it")
    p.add_argument("--repo", help="git checkout that contains adlc/ (default: this ADLC Framework)")
    p.add_argument("--base", help="base ref of the pull request, e.g. origin/develop")
    p.add_argument("--ack", nargs="?", const="", help="record that CHANGELOG was read for this version (default: the running version)")
    p.add_argument("--manifest", dest="version_manifest", help="task manifest for --ack; default: the active task")
    sub.add_parser("doctor", help="which ADLC Framework this process loaded, and whether PATH agrees")
    sub.add_parser("rails", help="prove the hard rails still refuse")
    sub.add_parser("cheatsheet", help="every subcommand and its required flags")
    p = sub.add_parser("guard")
    p.add_argument("--shell", help="classify and gate a shell command (git commit/push, gh pr create, ...)")
    p.add_argument("--write", dest="write_path", help="gate a file write against scope.approved_paths")
    p.add_argument("--read", dest="read_path", help="gate a Read of a dump file or oversized file")
    p.add_argument("--manifest", help="default: ADLC_TASK_MANIFEST or latest tasks/<id>/task-manifest.json")
    p.add_argument("--cwd", help="workspace root for relative write paths")
    p = sub.add_parser("manifest")
    p.add_argument("manifest"); p.add_argument("--to")
    p.add_argument("--next", action="store_true", help="every legal move and each precondition with its current state")
    p.add_argument("--apply", action="store_true", help="record the transition if every guard passes")
    p.add_argument("--note", default="")
    p.add_argument("--walk", action="store_true",
                   help="with --apply: move along the default path to --to, checking every state on the way (B98)")
    p.add_argument("--resume-state", help="with --to WAITING_FOR_USER: the state to resume to")

    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["cursor-rule"]:                # the live Cursor rule (.cursor/adlc.py rule)
        from . import cursor_rule
        return cursor_rule.run()
    if raw[:1] == ["hook"]:                       # platform hook protocol: stdin JSON -> stdout JSON (hook.py)
        from . import hook
        return hook.main(raw[1:])
    a = ap.parse_args(argv)
    if a.cmd == "ui":
        from . import ui
        return ui.serve(a.port, open_browser=not a.no_open, learn=a.learn, review=a.review)
    if a.cmd == "session-start":
        from . import session
        return session.run()
    try:
        if a.cmd == "testcase":
            if not pack.uses_testrig():
                res = Result.not_run("testcase", f"pack {pack.active_id()} has sdet.testrig=false")
            else:
                case_scope = a.scope or ("changed" if a.base else "all")
                res = testcase.run(Module(a.module_root, load_profile(module_profile(a.module_root, a.profile))), case_scope, a.base)
        elif a.cmd == "expected-diff":
            if not pack.uses_testrig():
                res = Result.not_run("expected-diff", f"pack {pack.active_id()} has sdet.testrig=false")
            else:
                res = expected_diff.run(Module(a.module_root, load_profile(module_profile(a.module_root, a.profile))), a.base, a.approvals)
        elif a.cmd == "secrets":
            res = secrets_scan.run(a.paths, a.base_dir, not a.no_gitleaks, a.allowlist)
        elif a.cmd == "dco":
            repo, base, upstream = a.repo, "", a.upstream
            if a.manifest:
                scope = (json.loads(Path(a.manifest).read_text(encoding="utf-8")).get("scope") or {})
                from . import records
                entry = records.repo_row(scope.get("repositories") or [], repo)
                repo = entry.get("path") or repo
                base = scope.get("base_commit") or entry.get("baseline_commit") or entry.get("base_commit") or ""
                if not upstream and entry.get("base_branch"):
                    upstream = f"{entry.get('upstream_remote') or 'upstream'}/{entry['base_branch']}"
            if not repo or not (a.range or base):
                res = Result.not_run("dco", "pass --repo and --range, or a --manifest that records the repository and its base")
            elif a.range:
                res = dco.run(repo, a.range)
                if upstream and res.status != "NOT_RUN":
                    dco.inherited(repo, upstream, a.range.split("..", 1)[0], res)
            else:
                res = dco.for_repo(repo, base, upstream)
            partial = bool(a.manifest and a.range and base and res.status == "PASS" and not dco.covers(repo, a.range, base))
            if partial:
                res.add("DCO-006", "WARN", f"not recorded: {a.range} leaves out commits of {base[:10]}..HEAD; run adlc dco "
                                           "--manifest <m> without --range")
            if a.manifest and not partial and res.status in ("PASS", "FAIL"):
                stamped = records.stamp_push_gate(a.manifest, "dco", res.status, "adlc dco", repo)
                if stamped.status == "FAIL":
                    res = stamped
        elif a.cmd == "branch":
            repo, upstream, base = a.repo, a.upstream, a.base
            if a.manifest and not (repo and upstream and base):
                doc = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
                manifest_scope = doc.get("scope") or {}
                entry = _scope_repo(manifest_scope.get("repositories") or [], repo)
                repo = repo or entry.get("path") or ""
                base = base or manifest_scope.get("base_commit") or entry.get("baseline_commit") or entry.get("base_commit") or ""
                if not upstream and entry.get("base_branch"):
                    upstream = f"{entry.get('upstream_remote') or 'upstream'}/{entry['base_branch']}"
            if not (repo and upstream and base):
                res = Result.not_run("branch-scope", "pass --repo, --upstream and --base, or a --manifest that records them")
            else:
                keys = a.story + (branch.manifest_keys(a.manifest) if a.manifest else [])
                allow = a.allow
                if a.manifest:
                    approved = branch.approved_commits(a.manifest)
                    allow = [x for x in a.allow if any(x.lower().startswith(p) or p.startswith(x.lower())
                                                       for p in approved)] + approved
                    skipped = [x for x in a.allow if x not in allow]
                res = branch.run(repo, upstream, base, keys, allow, a.pr_repo, a.pr_base, a.upstream_repo,
                                 prefix=not a.manifest or branch.prefix_required(a.manifest))
                if a.manifest and skipped:
                    res.add("BR-006", "INFO", f"--allow {', '.join(skipped)} ignored: no foreign_commit approval names "
                            "it (B145)")
                if a.manifest and res.status in ("PASS", "FAIL"):
                    from . import records
                    if a.upstream:
                        kept = records.record_base_branch(a.manifest, repo, a.upstream)
                        res.findings.extend(kept.findings)       # REC-002 says it was recorded; REC-007 a mismatch
                    stamped = records.stamp_push_gate(a.manifest, "branch_scope", res.status, "adlc branch", repo)
                    if stamped.status != "FAIL":
                        stamped = records.stamp_gate(a.manifest, "repo_ready", res.status, "adlc branch")
                    if stamped.status == "FAIL":
                        res = stamped
        elif a.cmd == "tools":
            res = tools.run(a.only, a.tools_task_type)
        elif a.cmd == "probe":
            res = tools.probe(a.command)
        elif a.cmd == "models":
            from . import models
            root = a.models_repo or "."
            if a.models_action == "set":
                res = models.set_model(root, a.model_state or "", a.model_id or "")
            else:
                res = models.show(root)
        elif a.cmd == "pack":
            if a.list:
                res = Result("pack", inputs={"packs": pack.list_ids(), "active": pack.active_id()})
                res.add("PCK-002", "INFO", f"packs: {', '.join(pack.list_ids())}; active={pack.active_id()}")
                res = res.finish()
            else:
                res = pack.run(a.set_pack)
        elif a.cmd == "scope":
            if not pack.uses_testrig():
                res = Result.not_run("scope", f"pack {pack.active_id()} has sdet.testrig=false")
            else:
                res = scope.run(Module(a.module_root, load_profile(module_profile(a.module_root, a.profile))), a.ref)
        elif a.cmd == "regression":
            allow = dict.fromkeys(a.allow_fail, "quality-gate exception")
            if a.reg_manifest:
                from . import regression_decision
                allow.update(regression_decision.deferred_tests(json.loads(Path(a.reg_manifest).read_text(encoding="utf-8"))))
            res = regression.run(a.baseline, a.candidate, allow)
            if a.baseline_from_user and res.status != "NOT_RUN":
                regression.user_baseline(res, a.reg_approver, a.max_age_days)
                res.status, res.summary = "PASS", ""
                res = res.finish()
            if a.out:
                from . import systest
                base_copy, cand_copy = (regression.snapshot(res, a.out) if res.status != "NOT_RUN"   # the base checkout
                                        else (a.baseline, a.candidate))                          # can go now (principle 9)
                res.inputs.update(baseline_sha256=systest.report_sha256(base_copy),
                                  candidate_sha256=systest.report_sha256(cand_copy),
                                  commit=systest.repo_head(a.candidate),     # REG-007 checks these
                                  worktree_digest=systest.repo_digest(a.candidate),
                                  tree=systest.repo_tree(a.candidate),                # B215: survives the commit
                                  dirty_paths=systest.repo_dirty_paths(a.candidate),   # I140: inert-only edits
                                  tested_commit=systest.tested_commit_from_runs(Path(a.out).parent, a.candidate))
                Path(a.out).parent.mkdir(parents=True, exist_ok=True)
                Path(a.out).write_text(res.to_json(), encoding="utf-8")
        elif a.cmd == "review-guide":
            from . import review_guide
            res = review_guide.run(a.repo, a.base, a.rvg_out, a.rvg_why)
        elif a.cmd == "creds":
            from . import creds
            res = (creds.merge(a.creds_from, a.creds_into, a.creds_tracked, a.creds_keys, a.creds_save)
                   if a.creds_action == "merge" else creds.restore(a.creds_into))
        elif a.cmd == "regression-decision":
            from . import regression_decision
            res = regression_decision.run(a.manifest, a.rgd_mode, a.approver, a.reason, a.rgd_repo, a.rgd_base, a.bug,
                                          a.record, a.rgd_class, a.rgd_follow_up)
        elif a.cmd == "coverage":
            if not pack.uses_coverage_cli():
                res = Result.not_run("coverage", f"pack {pack.active_id()} has sdet.coverage_cli=false")
            else:
                if not a.commons_jar and not a.commons_dir:
                    res = Result.not_run("coverage", "pass --commons-dir or --commons-jar")
                else:
                    res = coverage.run(a.commons_dir or "", a.module_root, a.module_code, a.offline, commons_jar=a.commons_jar,
                                       action=a.action, manifest_path=a.manifest)
        elif a.cmd == "compatibility":
            from .capabilities import compatibility
            res = compatibility(a.repo, a.ref, a.out, a.retired)
        elif a.cmd == "config-merge":
            from .capabilities import config_merge
            res = _analysis_out(config_merge(a.old_config, a.merged, a.merge_decision), a.analysis_out)
        elif a.cmd == "beans":
            from .capabilities import beans
            res = _analysis_out(beans(a.old_tree, a.merged_tree, a.bean_decision), a.analysis_out)
        elif a.cmd == "mocks":
            from .capabilities import mocks
            res = _analysis_out(mocks(a.repo), a.analysis_out)
        elif a.cmd == "split":
            from .capabilities import split_lint
            text = a.split_text or ""
            if a.split_file:
                text = Path(a.split_file).read_text(encoding="utf-8")
            res = split_lint(text)
        elif a.cmd == "deps":
            from .capabilities import deps_compare, deps_source
            if a.action == "compare":
                if not (a.deps_base and a.deps_branch):
                    ap.error("deps compare needs --base and --branch")
                res = deps_compare(a.deps_base, a.deps_branch, a.deps_severity)
            else:
                if not (a.gav and a.out):
                    ap.error("deps source needs <group:artifact:version> and --out")
                res = deps_source(a.gav, a.out)
        elif a.cmd == "local-dev":
            from .capabilities import scaffold
            res = scaffold(a.dest)
        elif a.cmd == "practice":
            from .practice import run as practice_run
            decisions = []
            if a.manifest:
                decisions = [str(row.get("key")) for row in json.loads(Path(a.manifest).read_text(encoding="utf-8")).get("decisions") or []
                             if isinstance(row, dict)]
            res = practice_run(a.repo, decisions)
        elif a.cmd == "http-contract":
            from . import http_contract
            res = http_contract.run(a.repo, a.evidence)
        elif a.cmd == "oracle":
            from . import http_contract
            res = http_contract.endpoints(a.repo, a.ref, a.out)
        elif a.cmd == "report":
            from . import http_contract
            res = http_contract.report_claims(a.report_file)
        elif a.cmd == "show":
            res = evidence.show(a.record)
        elif a.cmd == "wait":
            from .waitfile import wait
            res = wait(a.wait_file, a.wait_until, a.wait_timeout, a.wait_quiet)
        elif a.cmd == "run":
            res = evidence.capture(a.repo, a.out, command, a.report, a.cwd, a.env, a.timeout, a.fail_on,
                                   a.stall, a.role, a.kind, caller=os.getcwd(), switched=a.switched,
                                   expects=a.expects)
        elif a.cmd == "observe":
            from .observe import main_observe
            return main_observe(a)
        elif a.cmd == "run-bind":
            from . import runbind
            res = runbind.run(a.manifest)
        elif a.cmd == "rehearse":
            from . import rehearse
            res = rehearse.run(a.manifest)
        elif a.cmd == "service":
            from . import service
            if a.svc_action == "list":
                res = service.listing()
            elif not a.svc_name:
                res = Result.not_run("service", "--name is required")
            elif a.svc_action == "start":
                res = (service.start(a.svc_name, a.svc_cwd, command, a.ready_url, a.copy_from, a.ready_timeout,
                                     a.svc_env, a.svc_out) if a.svc_cwd and a.ready_url
                       else Result.not_run("service", "start needs --cwd and --ready-url"))
            elif a.svc_action == "health":
                res = service.health(a.svc_name, a.svc_out)
            else:
                res = service.stop(a.svc_name, a.svc_out)
        elif a.cmd == "clip":
            if command:
                res = clip.run_command(command, a.max_chars)
            elif a.file:
                res = clip.run(a.file, a.max_chars)
            else:
                res = Result.not_run("clip", "pass --file <log> or -- <command>")
        elif a.cmd == "evidence":
            res = evidence.run(a.record, a.repo)
        elif a.cmd == "change-scope":
            doc = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
            manifest_scope = doc.get("scope") or {}
            repo, base = a.repo, a.base
            entry = _scope_repo(manifest_scope.get("repositories") or [], repo)
            if not repo:
                repo = entry.get("path") or ""
            if not base:
                base = manifest_scope.get("base_commit") or entry.get("baseline_commit") or entry.get("base_commit") or entry.get("base_ref") or ""
            res = change_scope.run(repo, base, a.manifest) if repo and base else Result.not_run(
                "change-scope", "pass --repo and --base, or record scope.base_commit and a repository path")
        elif a.cmd == "test-integrity":
            res = test_integrity.run(a.repo, a.base, a.approvals, a.strict, a.ti_manifest)
        elif a.cmd == "migration":
            res = migration.run(a.repo, a.base)
        elif a.cmd == "trace":
            res = traceability.run(a.manifest)
        elif a.cmd == "coding-standards":
            res = coding_standards.run(a.repo, a.base, a.manifest, a.evidence, a.changed_lines)
        elif a.cmd == "robustness":
            res = robustness.run(a.repo, a.base, a.manifest, a.approvals)
        elif a.cmd == "requirement-clarity":
            res = requirement_clarity.run(a.manifest)
        elif a.cmd == "integration-disposition":
            res = integration.disposition(a.manifest)
        elif a.cmd == "dependencies-merged":
            res = integration.dependencies(a.manifest)
        elif a.cmd == "requirement-fit":
            res = requirement_fit.run(a.repo, a.base, a.manifest)
        elif a.cmd == "branch-env":
            res = branch_env.run(a.manifest)
        elif a.cmd == "defect-reports":
            res = defect_reports.run(a.manifest)
        elif a.cmd == "adapter-check":
            res = adapter_check.run(a.platform, a.target, a.sync)
        elif a.cmd == "evals":
            res = evals_run.run(a.run_evals, a.eval_pack)
        elif a.cmd == "cold-start":
            res = cold_start.run()
        elif a.cmd == "skill-surface":
            res = skill_surface.run()
        elif a.cmd == "start":
            res = task.run("start", a.task_id, a.task_type)
        elif a.cmd == "task":
            res = task.run(a.action, a.task_id, a.task_type, getattr(a, "task_out", None), getattr(a, "task_from", None),
                           a.task_base, a.task_branch, a.task_repos, a.task_report, getattr(a, "tracker_url", None),
                           getattr(a, "inherit_from", None), getattr(a, "from_jira", None), getattr(a, "no_ticket", None))
        elif a.cmd == "queue":
            from . import queue
            res = queue.run(a.action, a.jira, a.queue_type, a.fast, a.task_repos, a.task_base, a.pr_url,
                            a.task_id, a.reason)
        elif a.cmd == "slices":
            from . import slices
            res = slices.run(a.action, a.manifest, units=a.units, unit_id=a.slice_id, mode=a.mode, text=a.text,
                             repo=a.repo, base=a.base, packet=a.packet, heading=a.heading, to=a.rewind_to, note=a.note)
        elif a.cmd in ("status", "review", "approval", "limitation", "tracker", "exclude", "ac", "budget", "scope", "decision", "decide", "packet", "refs", "round", "upgrade", "pr",
                       "fresh-review", "comment-only", "as-built",
                       "results", "impl", "triage", "input-readiness", "quality-gate", "paths", "batch", "test-plan"):
            from . import records
            if a.cmd == "status" and getattr(a, "status_task", None):
                if Path(a.status_task).is_file():
                    a.manifest = a.manifest or a.status_task
                else:
                    a.task_id = a.task_id or a.status_task
            path = _task_manifest(getattr(a, "manifest", None), a.task_id)
            closed = False
            if not path and a.cmd == "status" and not a.task_id:
                path, closed = _latest_manifest(), True
            if not path:
                if a.task_id:
                    res = Result.not_run(a.cmd, f"task {a.task_id} not found under {task.tasks_root()}: run this from the "
                                         "repository that holds .adlc-work, or pass --manifest <path>")
                else:
                    res = Result.not_run(a.cmd, "no task manifest: pass --id, or activate a task")
            elif a.cmd == "status":
                res = records.status(path, closed)
            elif a.cmd == "pr":
                from . import pr_record, pr_story
                res = (pr_story.run(path, a.pr_out, a.pr_why, a.pr_repo_name) if a.action == "story"
                       else pr_record.record(path, a.pr_ref or "", a.pr_gh_repo, repo_dir=a.pr_checkout))
            elif a.cmd == "upgrade":
                from . import upgrade
                if a.action == "approve":
                    res = upgrade.approve_lines(path, a.up_approver, a.up_base)
                elif a.action == "deps":
                    from . import javalevel
                    res = javalevel.record(path, a.up_target, a.up_modules)
                elif a.action == "widen":
                    res = upgrade.widen(path, a.up_reason)
                else:
                    res = (upgrade.find_baseline if a.action == "baseline" else upgrade.show_class)(path)
            elif a.cmd == "round":
                from . import review_round
                if a.action == "plan" and a.rr_write:
                    res = review_round.write_plan(path, a.rr_force)
                elif a.action == "plan":
                    res = review_round.plan(path)
                elif a.action == "list":
                    res = review_round.show(path)
                elif a.action == "close":
                    res = review_round.close(path, a.rr_approver or "", a.rr_reason)
                elif not a.rr_id:
                    res = Result.not_run("round", "--comment <id> is required")
                elif a.action == "add":
                    res = review_round.add(path, a.rr_id, a.rr_summary or "", a.rr_class or "", a.rr_source, a.rr_files,
                                           a.rr_impacts)
                elif a.action in ("agree", "drop", "defer"):
                    res = review_round.decide(path, a.rr_id, {"agree": "agreed", "drop": "dropped",
                                                              "defer": "deferred"}[a.action],
                                              a.rr_why, a.rr_fix, a.rr_impacts, a.rr_files, a.rr_follow_up,
                                              a.rr_summary or "")
                else:
                    res = review_round.resolve(path, a.rr_id, a.rr_status or "", a.rr_note)
            elif a.cmd == "decide":
                from . import decide
                res = decide.run(path, a.decision_file, a.decide_apply)
            elif a.cmd == "exclude":
                res = records.exclude_add(path, a.ex_pattern, a.approver or "", a.reason or "")
            elif a.cmd == "tracker" and a.action == "link":
                res = records.tracker_link(path, a.key or "", a.url or "", a.approver or "", a.title, a.tracker_system,
                                           a.tracker_state)
            elif a.cmd == "tracker" and a.action == "state":
                res = records.tracker_state(path, a.tracker_state)
            elif a.cmd == "tracker" and a.action == "preview":
                res = records.tracker_preview(path)
            elif a.cmd == "tracker":
                res = records.tracker_waive(path, a.approver or "", a.reason or "", a.scope, a.subtasks)
            elif a.cmd == "ac" and a.action == "import":
                res = records.ac_import(path, a.ac_file or "")
            elif a.cmd == "ac" and a.action == "amend":
                res = records.ac_amend(path, a.ac_id or "", a.ac_text or "", a.ac_by or "", a.ac_reason or "")
            elif a.cmd == "budget" and a.action == "estimate":
                from . import budget_plan
                res = budget_plan.estimate(path, a.bud_like, a.bud_scale)
            elif a.cmd == "budget":
                res = records.budget_set(path, {k[4:]: v for k, v in vars(a).items() if k.startswith("bud_")
                                                and k not in ("bud_approver", "bud_reason", "bud_hot", "bud_like", "bud_scale")},
                                         a.bud_approver or "", a.bud_reason or "", hot=a.bud_hot)
            elif a.cmd == "ac" and a.action == "link":
                res = records.ac_link(path, a.ac_id or "", a.ac_tests, a.ac_kind, a.ac_code)
            elif a.cmd == "ac" and a.action == "remove":
                res = records.ac_remove(path, a.ac_id or "", a.ac_by or "", a.ac_reason or "")
            elif a.cmd == "ac":
                res = records.ac_add(path, a.ac_id or "", a.ac_text or "", a.api, a.nfr)
            elif a.cmd == "results":
                res = records.import_results(path, a.results_from)
            elif a.cmd == "impl":
                res = records.impl_record(path, a.reuse, a.notes)
            elif a.cmd == "triage":
                res = records.triage_record(path, a.triage_class, a.hypothesis, a.evidence, a.fingerprint)
            elif a.cmd == "batch":
                res = records.batch_record(path, a.batch_id, a.batch_status, a.batch_file, a.batch_container,
                                           a.batch_evidence)
            elif a.cmd == "input-readiness":
                res = records.input_ready(path)
            elif a.cmd == "quality-gate":
                res = records.quality_gate(path)
            elif a.cmd == "paths":
                res = records.scope_set(path, a.scope_path, a.base_commit, getattr(a, "base_repo", None))
            elif a.cmd == "test-plan":
                res = records.test_plan_set(path, a.tp_kind, a.tp_env, a.tp_suites, a.tp_cases)
            elif a.cmd == "decision":
                res = records.decision_add(path, a.decision_key, a.decision_value, a.decision_by, a.decision_source,
                                           a.action == "reopen")
            elif a.cmd == "review" and a.findings_file:
                res = records.review_findings(path, a.review, a.findings_file)
                if a.result and res.status == "PASS":
                    res = records.review_record(path, a.review, a.result, a.reviewer, a.condition, a.review_evidence)
            elif a.cmd == "review":
                res = records.review_record(path, a.review, a.result or "", a.reviewer, a.condition, a.review_evidence)
            elif a.cmd == "packet":
                res = records.packet_submit(path, a.packet_state, a.packet_agent, a.packet_context)
            elif a.cmd == "fresh-review":
                from . import packets
                res = packets.build_fresh(path)
            elif a.cmd == "comment-only":
                from . import comment_only
                res = comment_only.run(path)
            elif a.cmd == "refs" and a.action == "check":
                from .capabilities import refs_check
                res = refs_check(a.ref_path, a.upstream)
            elif a.cmd == "refs":
                from . import packets
                res = packets.prefetch(path, a.ref_url)
            elif a.cmd == "as-built":
                res = records.as_built_record(path)
            elif a.cmd == "approval" and a.action == "list":
                res = records.approval_list(path)
            elif a.cmd == "approval" and a.action == "request":
                res = records.approval_request(path, a.for_action or "", a.scope)
            elif a.cmd == "approval" and a.action == "session":
                res = records.session_reset(path, a.session_id or "")
            elif a.cmd == "approval" and a.action == "batch":
                res = _approval_batch(a)
            elif a.cmd == "approval" and a.action == "remove":
                if not a.approver or not a.reason:
                    res = Result("approval-remove", inputs={"manifest": path})
                    res.add("REC-001", BLOCK, "pass --approver and --reason")
                    res.finish()
                elif a.for_action and not a.gate:      # B170: retire an incomplete approval record
                    res = records.approval_retire(path, a.for_action, a.approver, a.reason)
                else:
                    res = records.approval_remove(path, a.gate or "", a.approver, a.reason)
            elif a.cmd == "approval" and a.rule == "TIN-009":
                # B214: TIN-009 is cleared only by test_change records. ARCH-REVIEW-FIXES wrote --rule TIN-009 for five
                # files into approvals.yaml, where TIN-009 is never read, so the person's yes counted for nothing.
                res = _test_change_records(a, path, a.target or "")
            elif a.cmd == "approval" and a.rule:
                if not a.approver or not a.reason:
                    res = Result("approval-rule", inputs={"manifest": path})
                    res.add("REC-001", BLOCK, "pass --approver and --reason")
                    res.finish()
                else:
                    from .expected_diff import add_rule
                    target = a.approvals_file or str(Path(path).parent / "approvals.yaml")
                    # I121: several targets, one reason, one command (batch C needed 12 lines for 12 moved tests)
                    items = [t.strip() for t in (a.target or "").split(",") if t.strip()] or [""]
                    done = [add_rule(target, a.rule, t, a.approver, a.reason, a.ac) for t in items]
                    res = next((r for r in done if r.status != "PASS"), None) or done[-1]
                    if res.status == "PASS" and len(done) > 1:
                        res.summary = f"recorded {a.rule} for {len(done)} targets in {Path(target).name}"
            elif a.cmd == "approval":
                if not a.approver or not a.reason:
                    res = Result("approval-add", inputs={"manifest": path})
                    res.add("REC-001", BLOCK, "pass --approver and --reason")
                    res.finish()
                else:
                    targets = [t for t in (a.targets or "").split(",") if t]
                    gates = [g for g in (a.gates or "").split(",") if g]
                    if a.for_action == "test_change":
                        # B214: a test_change counts by its file, so --target wins over a free-text --scope (before,
                        # --scope won and the five --target files of ARCH-REVIEW-FIXES were dropped without a word)
                        res = _test_change_records(a, path, a.target or a.scope or "")
                    else:
                        # B165: --target names the object as --scope does (TIN-009's remediation says --target)
                        scope, note = a.scope or a.target or "", None
                        if a.for_action == "scope_change" and a.target:
                            # B223: a scope_change grants the paths it names; --target wins over a sentence in
                            # --scope, which is kept as the note (before, the prose granted nothing)
                            scope = " ".join(t.strip() for t in a.target.split(",") if t.strip())
                            note = a.scope if a.scope and a.scope != a.target else None
                        res = records.approval_add(path, a.for_action or "", a.approver, a.reason, scope,
                                                   a.gate, a.exception,
                                                   a.follow_up, a.no_follow_up, a.human_evidence, targets, gates,
                                                   a.expires, a.for_later, budget_limit=a.budget_limit, note=note,
                                                   for_repo=getattr(a, "for_repo", False))
            else:
                res = records.limitation_add(path, a.lim, a.text, a.ref, a.follow_up, a.no_follow_up, a.lim_by)
        elif a.cmd == "ci-coverage":
            from . import ci_coverage
            res = ci_coverage.run(a.manifest)
        elif a.cmd == "resume":
            from . import handover
            res = handover.run(a.task_id, all_open=getattr(a, "resume_all", False))
        elif a.cmd == "gates":
            from . import gates
            path = a.manifest or (str(task.tasks_root() / a.task_id / "task-manifest.json") if a.task_id
                                  else str(workspace.active_manifest()[0] or ""))
            res = gates.refresh(path, a.state, a.every, a.rerun, a.force) if path and Path(path).is_file() \
                else Result.not_run("gates-refresh", f"no task manifest: {path or 'no active task; pass --id'}")
        elif a.cmd == "discover":
            res = discover.run(a.repo, a.module, a.out, a.force, a.base)
        elif a.cmd == "diff-coverage":
            res = diff_coverage.run(a.repo, a.base, a.jacoco, a.threshold, a.include)
        elif a.cmd == "usage":
            if a.ledger:
                root = task.tasks_root()
                res = usage.ledger(str(root))
            else:
                path = a.manifest
                if not path:
                    found, _why = workspace.active_manifest()
                    path = str(found) if found else ""
                if not path or not Path(path).is_file():
                    res = Result.not_run("usage", "no task manifest: pass --manifest or activate a task")
                else:
                    res = usage.mark(path, a.mark) if a.mark else usage.report(path, a.transcript, a.out)
        elif a.cmd == "learn":
            from . import learn
            path = _task_manifest(a.manifest, None)
            res = (learn.run(a.learn_action, str(path), a.learn_level, a.question, a.learn_text) if path
                   else Result.not_run("learn", "no task manifest: pass --manifest"))
        elif a.cmd == "housekeeping":
            path = _task_manifest(getattr(a, "manifest", None), getattr(a, "task_id", None))
            if not path:
                res = Result.not_run("housekeeping", "no task manifest: pass --manifest or --id")
            else:
                from .brief import housekeeping
                res = housekeeping(path)
        elif a.cmd == "cheatsheet":
            print(_cheatsheet(ap))
            return 0
        elif a.cmd == "doctor":
            from . import version
            res = version.doctor()
        elif a.cmd == "rails":
            from .rails import run
            res = run()
        elif a.cmd == "version":
            from . import version
            if getattr(a, "ack", None) is not None:
                path = a.version_manifest
                if not path:
                    found, _why = workspace.active_manifest()
                    path = str(found) if found else ""
                res = version.acknowledge(path, a.ack or None) if path else Result.not_run(
                    "version", "pass --manifest or activate a task")
            else:
                res = version.run(a.repo, a.base)
        elif a.cmd == "guard":
            from .guard import find_active_manifest
            man = a.manifest or (str(find_active_manifest(cwd=a.cwd)) if find_active_manifest(cwd=a.cwd) else None)
            if a.shell is not None:
                res = guard.check_shell(a.shell, man)
            elif a.write_path:
                res = guard.check_write(a.write_path, man, a.cwd)
            elif getattr(a, "read_path", None):
                res = guard.check_read(a.read_path, a.cwd)
            else:
                res = Result.not_run("guard", "pass --shell, --write or --read")
        else:
            if getattr(a, "resume_state", None):
                doc = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
                doc["resume_state"] = a.resume_state
                Path(a.manifest).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                manifest.stamp_manifest(a.manifest)
            if a.next:
                res = manifest.next_report(a.manifest)
            elif a.to and a.apply and a.walk:
                res = manifest.walk(a.manifest, a.to, a.note)
            elif a.to and a.apply:
                res = manifest.apply(a.manifest, a.to, a.note)
            else:
                res = manifest.transition(a.manifest, a.to) if a.to else manifest.check(a.manifest)
    except Exception as e:  # a validator that crashes must never read as PASS
        res = Result.not_run(a.cmd, f"{type(e).__name__}: {e}")

    out = res.to_json() if a.json else res.to_text()
    sys.stdout.buffer.write((out + "\n").encode("utf-8"))
    return EXIT[res.status]


def _test_change_records(a, path: str, files: str) -> Result:
    """One test_change record per file named (I91: several comma-separated, one command). A free-text --scope given
    beside --target is kept as the record's note."""
    from . import records
    if not a.approver or not a.reason:
        res = Result("approval-add", inputs={"manifest": path})
        res.add("REC-001", BLOCK, "pass --approver and --reason")
        return res.finish()
    scopes = [s.strip() for s in files.split(",") if s.strip()] or [""]
    note = a.scope if a.scope and a.target and a.scope != a.target else None
    results = [records.approval_add(path, "test_change", a.approver, a.reason, scope, note=note) for scope in scopes]
    res = results[0]
    for more in results[1:]:
        res.findings.extend(more.findings)
    if len(results) > 1:
        res.summary = ""
        res.finish()
        if res.status == "PASS":
            res.summary = f"recorded test_change for {len(results)} files"
    return res


def _approval_batch(a) -> Result:
    """I121: the person records a stage's approvals with one command. The agent writes the lines to a file and shows
    them with the file's sha256; the person runs `approval batch --lines <file> --sha256 <hex>`. A file changed after
    it was shown does not match and nothing runs. Only `approval add` / `approval remove` lines for this task are
    accepted, and each runs exactly as if typed, with every check it has alone (an agent approver, a subagent, a missing
    field). The first line that fails stops the batch; `--from N` resumes there after it is fixed."""
    import hashlib
    import shlex
    res = Result("approval-batch", inputs={"file": a.batch_file or "", "task": a.task_id or a.manifest or ""})
    if not a.batch_file or not a.batch_sha:
        res.add("REC-001", BLOCK, "pass --lines <file> and --sha256 <the first 12+ hex shown with it>")
        return res.finish()
    if not a.task_id:
        res.add("REC-001", BLOCK, "pass --id <task>: every line must be for that task")
        return res.finish()
    try:
        raw = Path(a.batch_file).read_bytes().replace(b"\r\n", b"\n")
    except OSError as e:
        res.add("REC-001", BLOCK, f"cannot read {a.batch_file}: {e}")
        return res.finish()
    digest = hashlib.sha256(raw).hexdigest()
    want = a.batch_sha.strip().lower()
    if len(want) < 12 or not digest.startswith(want):
        res.add("APR-004", BLOCK, f"{a.batch_file} has sha256 {digest[:12]}, not {want[:12]}: it is not the file you "
                                  "were shown; read it again before running it")
        return res.finish()
    plan = []
    for n, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        try:
            words = shlex.split(text)
            ops = [w for w in shlex.shlex(text, posix=True, punctuation_chars=True) if w and set(w) <= set("();<>|&")]
        except ValueError as e:
            res.add("REC-001", BLOCK, f"line {n} does not parse: {e}")
            return res.finish()
        # I158: the plan stage's person decisions in one file: approvals, the budget sized from the plan, a waiver
        at = next((i for i, w in enumerate(words) if w in ("approval", "budget", "tracker", "round", "exclude")), None)
        argv = words[at:] if at is not None else []
        # a review round's close is a person decision of the plan stage too (I154): one batch, not one more command
        allowed = {"approval": ("add", "remove"), "budget": ("set",), "tracker": ("waive",), "round": ("close",),
                   "exclude": ("add",)}
        if not argv or len(argv) < 2 or argv[1] not in allowed.get(argv[0], ()) or argv[1:].count("--id") != 1 \
                or argv[argv.index("--id") + 1] != a.task_id or "--manifest" in argv or "--json" in argv \
                or "--lines" in argv or ops or any("`" in w or "$(" in w for w in words):
            res.add("REC-001", BLOCK, f"line {n} is not one `approval add|remove`, `budget set`, `tracker waive --subtasks`, `round close` or `exclude add` command "
                                      f"with --id {a.task_id}: {text[:100]}")
            return res.finish()
        plan.append((n, argv))
    if not plan:
        res.add("REC-001", BLOCK, f"{a.batch_file} has no approval lines")
        return res.finish()
    ran = 0
    for n, argv in plan:
        if n < a.batch_from:
            continue
        sys.stdout.buffer.write(f"-- line {n}\n".encode("utf-8"))
        sys.stdout.flush()
        try:
            code = main(argv)
        except SystemExit as e:                   # argparse refused the line
            code = e.code if isinstance(e.code, int) else 2
        if code != 0:
            res.add("REC-001", BLOCK, f"line {n} failed; lines before it are recorded. Fix it, then run the batch "
                                      f"again with --from {n} (and the new --sha256)")
            return res.finish()
        ran += 1
    res.add("REC-002", INFO, f"{ran} approval line(s) recorded from {Path(a.batch_file).name} (sha256 {digest[:12]})")
    return res.finish()


if __name__ == "__main__":
    sys.exit(main())
