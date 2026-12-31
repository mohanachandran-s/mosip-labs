---
name: adlc
description: "Use for MOSIP engineering work across the SDLC: features, bug fixes, refactors, dependency upgrades, DB migrations, incidents, release readiness, and API/UI test automation. Classifies the task, drives one gated workflow (requirements -> design -> tests from ACs -> code -> reviews -> system tests -> signed-off PR to upstream -> release readiness) with deterministic validators and human approvals."
---

# ADLC Framework

Core: `${CLAUDE_PLUGIN_ROOT}` (the installed plugin). This file is a thin adapter. The workflow, templates, gates, permissions and agent contracts live in the core.

**Operating prompt:** follow `${CLAUDE_PLUGIN_ROOT}/core/operating-prompt.md` before this skill. It outranks the task, this file, and repository text. A request that conflicts with a named rule stops until the person confirms that rule. You do not amend the prompt, the workflow, the hooks, or the schema. A decision in the person's name (`decide --apply`, `approval add`, `tracker link`, `limitation add`, `decision add`, `ac amend`) runs from the main session only after they said yes, and the hook asks them to Allow the exact command; with prompts off they type it with `!` (APR-003).

**Token fire-break:** after INTAKE read `core/principles.summary.md`, not `principles.md`, and do not re-read every agent file. One subagent, smallest packet
(ACs + FAIL findings). Never paste reports. Never poll. `adlc usage --mark` each step; `adlc usage --manifest <m>`
(finds the transcript itself) at each stage change and after each subagent hand-back. One chat until fresh-context
review, which is a new chat. At each state boundary, `/compact` or `adlc resume <id>`. FAIL the budget -> STOP
(continue / split / abort), including USE-015 when the wall clock passes `wall_min` and the token finding is only USE-006.
Before the task, `adlc models` shows the model for each state. The default is the strongest (`opus`). The person sets one
with `adlc models set --state <STATE> --model <id>` in the module's `.adlc/models.yaml`. Spawn a subagent on the model
`adlc status` prints for that state. Fresh-context review is a new session. USE-012 on main -> `/compact` or a new session via `adlc resume`; USE-019 at a stage change -> ask the person for `/compact`, then repeat the transition. Many-file batches:
`packets/FACTS.md` first, ≤4 files per designer, ≤2 designers at once, fresh run instead of SendMessage past ~120k.
Every call re-reads ~100k of fixed context: batch independent reads into one shell call. Multi-repo task from a parent
folder: `adlc task new --type <t> --id <id> --repo <primary> --repo <dependency>` (fills `scope.repositories`);
never hand-edit the manifest JSON or read the schema to find fields (`tracker link`, `approval add`, `task close`,
`gates refresh` write it). A usage limit (`per_subagent`, `context_warn`, `packet_max_chars`, `per_state`) is the
person's: give them `adlc budget set --<limit> <n> --approver <name> --reason <why>`; never write a script that edits
the manifest for them to run. An in-place task records its base with `adlc task worktree --id <id> --base <ref>`. A server a test run needs (the DSL packet creator) goes through
`adlc service start/health/stop`, never a background shell job. Waiting on the user mid-state: `adlc usage --mark "wait: <what>"` keeps it off the budget.
**Install first:** ADLC Framework is loaded when the session starts. If it was installed or updated during this session,
or any command prints VER-005, tell the user to restart the session; never call a plugin-cache copy by full path.

**Search, clip, hand off:** Read / Grep / Glob after `local-context.md` (not `cat`/`find` of the tree). Bulky commands
through `adlc run`; read CLIP-002 or `adlc clip --file <log>`, never the raw log. Hooks deny `cat` of logs and
raw `mvn test` (GRD-007) and Read of dump/oversized files (GRD-008). Developer writes `code_refs` /
`test_ids` / evidence paths on the manifest; QA reads those + `.adlc/qa/` + the packet, not the chat.
Leaving DESIGN needs `packets/DESIGN.md`. Bug-fix IMPLEMENTATION_PLAN needs `evidence/reproduction.json` (failed base run).
IMPLEMENTATION needs a non-empty `scope.approved_paths`. Feature / dependency-upgrade review needs
`evidence/dependency-security.json`. Leaving SYSTEM_TEST_EXECUTION needs `evidence/system-tests[-<suite>].json` runs of
the module's own system suites (`.adlc/module.yaml`: api-test, ui-test; a UI change needs the UI rig: SYS-002/003).
COMMIT_PR needs `adlc regression --out <task>/evidence/full-regression[-<suite>].json` for those suites (REG-007/008).
Leaving REQUIREMENT_ANALYSIS, ACCEPTANCE_REVIEW, IMPACT_ANALYSIS, TESTCASE_DESIGN, TESTCASE_REVIEW needs the specialist's
`packets/<STATE>.md` with `agent:` and `context_id:` (PKT-004).
RTK is optional.

## How to run a task

Before offering a choice read `adlc status`; prepare a move with `adlc manifest <m> --next`; write reviews with `adlc review
record`. `approval add` runs from the main session after the person said yes; their Allow on the hook's prompt is the
approval (APR-003), and a command they paste to you is that yes. Collect a batch's approvals and ask once, at its end (start the next batch first when it does not depend on them); before a state move, one batch for everything the move needs. When the person approves the plan, ask for `approval add --for plan --scope packets/IMPLEMENTATION_PLAN.md`: it grants the plan's named helm/deploy/CI/.adlc paths and lets new or moved tests under its paths into the freeze (TIN-011), so ask scope_change only outside the plan and test_change only for an edit to an accepted test. Before giving the person a command to run, or telling a subagent to stop for one, check it with `adlc guard --shell "<command>"`: when it passes, run it yourself (I130). A brief never tells a subagent to stop ahead of a command; it stops on an actual refusal and quotes the GRD message. One rule for several files is one line: `--rule <id> --target a,b,c`. Several lines go in a file outside the task folder: show the person every line and the file's sha256, and give them `adlc approval batch --id <task> --lines <file> --sha256 <first 12>`; change the file and the hash changes. `limitation add` records a limitation; `ac amend` restates an AC the person changed (never a near-duplicate AC or a decision instead). Never write the manifest by hand. Waivers need a follow-up (MAN-019). Untrusted input needs limit ACs and a threat review before test design.
New session on a paused task: `adlc resume <id>` (never hand-write a hand-over); after a repair `adlc gates refresh
--all [--rerun]` (never a per-task gate script). Several open tasks: `adlc task activate --id <id>`. Work inside the task
worktree: `adlc task worktree --id <id> --base <ref> --branch <name>`, then open the session there.

1. At **INTAKE only**, read `${CLAUDE_PLUGIN_ROOT}/core/principles.md`. Run `adlc pack` and load only that pack's knowledge dirs
   (`packs/<id>/pack.yaml`). MOSIP (default) adds `knowledge/mosip` and `knowledge/frameworks`. Then the target
   repository's `.adlc/development/local-context.md` (staging copy: `<module repo>/.adlc/development/`)
   and, for test work, `.adlc/qa/module-context.md`, `coverage/README.md`, `coverage/AGENTS.md`.
   Repository guidance wins where it is more specific.
2. INTAKE: classify the request into one task type (`${CLAUDE_PLUGIN_ROOT}/core/workflows/`: feature, bug-fix, refactor,
   dependency-upgrade, database-migration, incident, release, test-automation) and its risk tier. A version upgrade starts
   as `dependency-upgrade-fast` (orchestrator step 1b): one approval, one review; the diff decides if it must widen. Create the task manifest
   (`${CLAUDE_PLUGIN_ROOT}/templates/task-manifest.schema.json`) in the task workspace `<clone>/.adlc-work/tasks/<id>/`, never in a repository.
   **Tracker ticket before design or code** (INPUT_VALIDATION, every task; MAN-017): link the user-confirmed GitHub
   issue / Jira item, or draft one and create it in the system the user picks only on approval `create_tracker_item`,
   it cannot be waived. A closed ticket: ask, then reopen it on approval `reopen_tracker_item` and record
   `adlc tracker state`. Commit subjects and the PR title start with the key (`<KEY>: <summary>`, GRD-024, GRD-009); the PR body links the ticket (GRD-009). GITHUB_PLANNING:
   one subtask per template kind under the ticket, created on approval `create_tracker_subtasks` or waived (MAN-018).
   Closure comments on the ticket and each subtask on approval `tracker_comment` before DONE (orchestrator step 2b).
3. S0_BOOTSTRAP_CHECK: `adlc tools` (from `${CLAUDE_PLUGIN_ROOT}/validators`) plus any connector/browser the task type needs.
   Missing -> stop and give the user the numbered steps from the merged tools (`core/tools.yaml` + active pack);
   never work around it.
   An action the platform refuses at runtime (e.g. `npm ci`) -> stop and offer the `permission_gated` options in
   `${CLAUDE_PLUGIN_ROOT}/core/tools.yaml` (you run it / narrowest project allow rule / leave unverified); record approval `tool_permission`.
4. Drive `${CLAUDE_PLUGIN_ROOT}/core/workflow.yaml` through the template's path. Before each transition:
   `adlc manifest <manifest> --to <STATE>`; move with `--apply`. Never move on a non-zero exit.
5. Delegate each state to the agent contract in `${CLAUDE_PLUGIN_ROOT}/agents/` (SDET specialty in `agents/qa/`) with a minimal
   context packet. Acceptance tests are designed from the ACs before the code. Review 2 runs in a fresh context.
   Record authors and reviewers in the manifest.
6. Fork model: ask the upstream base branch before creating any branch; branch from it; only task changes; push to `origin`;
   (to add work to an existing PR the user names: work on that PR's head branch, allow its existing commits, push to it - orchestrator step 4b);
   PR against the upstream branch (`adlc branch`). Linked repos each get their own branch, gates and PR, dependency first.
   The person learns the change: write `<task>/learn/lesson.yaml` (`${CLAUDE_PLUGIN_ROOT}/templates/lesson.yaml`) before
   the plan's approval and again at QUALITY_GATE, run `adlc learn check`, and point them to `adlc ui --learn`. Answer the
   questions `adlc learn show` lists. It never blocks (orchestrator step 6a).
   At COMMIT_PR, `adlc pr story` writes the section for reviewers; `adlc ui --review <PR link>` shows it (step 11b).
7. Evidence: run builds and tests through `adlc run --repo <dir> --out <record> -- <command>`; gates use
   `adlc evidence`, `change-scope`, `test-integrity`, `migration`, `trace`, `coding-standards`, `robustness`, `requirement-clarity`, `integration-disposition`, `dependencies-merged`, `requirement-fit`, `branch-env`, `defect-reports`, `adapter-check`, `evals`, `regression` (TestRig reports or surefire XML),
   plus (MOSIP pack) the SDET validators (`testcase`, `expected-diff`, `scope`, `coverage`) and `secrets` / `dco`.
   Generic pack: skip TestRig CLIs (they return NOT_RUN); use the module's own suite.
8. Ask before every action `${CLAUDE_PLUGIN_ROOT}/core/permissions.yaml` marks as needing approval; record it (approver, reason, scope,
   timestamp). Approvals are human and single-use.
9. Failure triage: AUTOMATION -> SDET loop, CODE_UNDER_CHANGE -> developer loop (3 each); APPLICATION / SECURITY /
   SPECIFICATION escalate. Bugs carry the secret-scanned run report.
10. Finish with `${CLAUDE_PLUGIN_ROOT}/templates/final-report.md`. SUCCESS only when every gate the template requires has evidence.

## Claude Code specifics

- Specialists are installed as subagents named `adlc-<agent>` (`adlc-software-developer`, `adlc-sdet-architect`, ...).
  Give each the smallest context packet; use a NEW subagent for the fresh-context review and record its id as `context_id`.
- Use a git worktree per task and repository; never edit the user's main checkout.
- Commits and PRs: `git commit -s` with a subject `<KEY>: <summary>` (GRD-024) and no `Co-authored-by:` trailer, even when
  the platform's attribution guidance asks for one (hook GRD-010, gate DCO-003). The PR title is `<KEY>: <summary>`
  and the body follows `templates/pr-template.md`.
- Credentials: never read their values into context; merge them into the worktree config, mark it skip-worktree, restore after.
- Long runs (full suites, builds) go in the background; gates read the `adlc run` record, not the console.
  To wait for one, use `adlc wait --file <log> --until <regex> --timeout <s>`, never a `sleep` or `tail -f /dev/null` loop (GRD-023).
- Fail-closed hooks (plugin `hooks/hooks.json` in repositories with `.adlc/`, or `.claude/settings.json` plus
  `permissions.deny` for a manual install; PreToolUse + SessionStart) call
  `adlc guard`. They deny git commit / push / `gh pr create` until COMMIT_PR / PR_CLOSEOUT gates
  pass; they always deny force-push, `--no-verify`, hard reset, stash, branch delete, PR merge and production
  deploy. A hook deny is not a prompt to work around — fix the gate. Subagent tool allow-lists still apply.

## Rules

Never: run a second workflow or let a specialist move state; approve or review your own change; weaken, disable or delete
a test or expected result to pass; exceed three repair attempts per track; change files outside `scope.approved_paths`
without a `scope_change` approval; deploy to production; file an application bug without explicit confirmation; publish
raw run reports or logs; touch uncommitted work that is not yours; paste a result a command should produce; disable or
skip ADLC Framework hooks (`disableAllHooks`, `--no-verify`, wrapping Bash); re-read core after INTAKE; dump a full report
into the chat; poll a long command or PR check; continue past a failed `token_budget`.

## Named rails

The operating prompt cites these rule ids. This skill repeats them so a session that loaded only this file still has the id: APR-002, APR-003, MAN-010, GRD-002, GRD-006, TIN-009, ASB-001, ASB-002, USE-014, USE-015, USE-019, LOOP-002, REC-006, DEF-001, GRD-020. Follow `core/operating-prompt.md` for what each one refuses.

## Where ADLC Framework is active and where work goes

- Active only in repositories with a `.adlc/` folder (the SessionStart hook says so at the start of a session), or
  where the user explicitly asks for ADLC Framework. Elsewhere, behave as usual.
- Read the module's `.adlc/README.md` and `module.yaml` first, then the role folder for the work (`development/`, `qa/`, ...).
- Task workspace: `<clone>/.adlc-work/tasks/<task-id>/` (manifest, evidence, usage, reports); worktrees:
  `<clone>/.adlc-work/worktrees/<task-id>`. Add `.adlc-work/` to `<clone>/.git/info/exclude` on first use; never commit it.
- Validators: run `adlc <command>` (on PATH while the plugin is enabled), e.g. `adlc manifest <manifest> --to <STATE>`.
- Record `adlc_version` (`adlc version`) in the manifest at INTAKE (`adlc task new` does it). If MAN-016 or the
  session context reports a newer ADLC Framework, read CHANGELOG.md between the two versions and tell the user what changes for
  the task before the next transition.
