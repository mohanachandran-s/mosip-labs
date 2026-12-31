# ADLC Framework changelog

Every change that ships to users raises the version in `.claude-plugin/plugin.json` and `VERSION` (CI: `adlc version`),
because Claude Code updates an installed plugin only when that version changes. A task records the version it started on
(`adlc_version`); when a session runs a newer ADLC Framework, the agents read the entries in between.

- **PATCH**: a fix; no rule or gate becomes stricter.
- **MINOR**: a new or stricter rule, gate, validator or agent. Tasks in progress continue; the agent tells the user what
  changed for them.
- **MAJOR**: a change that can break a task in progress (state machine, manifest schema). Finish or restart open tasks.

## 1.9.0

MINOR. The person learns the change, not only approves it. Nothing here blocks. A task started before 1.9.0
gets no lesson by itself; the Learn tab gives the text to paste in its chat to get one.

- **`adlc ui` has a Learn tab.** It says in plain words what the current step is for, explains the problem and the
  change, follows one real example before and after with the real lines of code, lets the person choose before it shows
  what was chosen and why, asks them to explain it back, and takes their questions. `adlc ui --learn` opens on it.
- **The agent writes the lesson, `<task>/learn/lesson.yaml`** (templates/lesson.yaml), with the plan and again when the
  change is finished, for the task types where someone has to own the change. `adlc learn check` refuses a lesson with a
  missing part (LSN-002) or a code reference that is not there (LSN-003). Leaving IMPLEMENTATION_PLAN and QUALITY_GATE
  warns when the lesson is missing (LSN-001).
- **The person says how well they know the module once** (`adlc learn level --level new|some|well|off`, or on the page).
  It sets how much is explained. `off` means no lessons for that module.
- **Questions asked on the board reach the session** after its next shell command, once, and again at the next state move
  (LSN-004) and in the session brief. The page cannot wake a stopped session: it gives the text to paste in the chat.
  `adlc learn answer` puts the answer on the board.
- **The page answers a question itself, in seconds.** Ask starts one read-only run of the Claude Code on the person's
  machine with the lesson, the handoff and the code (tutor.py). It has no shell, edits, web, MCP servers or hooks, and
  settings, key and log files are closed to it. It uses the person's Claude allowance. `ADLC_LEARN_HELPER=off`, or no
  Claude Code, leaves the question to the session. This holds for every open task, also one started on an older version.
- **The page gives feedback on the person's own explanation.** "Check my explanation" says what is right, what is not
  correct and what is missing, then asks one question, in the language they wrote in. The model answer shows only on
  "Show the answer". It is the same read-only run as for a question; without it the page shows the model answer.
- **An answer or feedback older than the lesson says so,** with a button to ask again. The risks are always on the page,
  Refresh stays on the open task, a pressed button shows that it is saving, and the page fits a phone.
- **What changed: how big the change is.** Counted by Git: how many files are new, edited, moved and deleted, grouped by
  what they are for in plain words, with the names one click away. The helper gets the same list. It says when other
  tasks use the same folder, and when the task did not record where it started.
- **Happening now shows whether the task still moves:** since when it is in this step, when work was last recorded, and
  the usual next step. The page opens on the task read last, until another task becomes active.
- **A reviewer opens the pull request as a page: `adlc ui --review <PR link>`.** The change in one minute, before and
  after, where to look first, the files by kind with moved ones apart, the decisions, the risks, the proof and what was not
  tested. Questions are answered on the reviewer's own computer, read-only, from the PR's code and the code before it, with
  the file and line; what the code can't tell becomes a question for the author. It needs `gh`, no task and no session.
- **`adlc pr story` writes the section that page reads** into `packets/pr-story.md`, for the PR description at COMMIT_PR:
  visible text, from the lesson (new part `review:`), the why lines and the gate records, never from the person's own
  answers. A possible secret or a path of this computer stops it (STY-003); a missing part only warns (STY-002).
- What the person ticked as "can do without help" is kept per module in `~/.adlc/learning.json`, on their machine only.
- **The check after each shell command is fast in a task with many changed files.** It read the task's template and the
  module's config again for every changed file, so with 2,478 of them it was cut off at its 30 second limit and its
  findings were lost. Both are read once now; what it refuses is the same.
- A badly written manifest in another open task no longer crashes the plan approval and `adlc status` of the task beside
  it: the overlap check leaves that task out.
- `adlc ui` started in a folder with no tasks says which folder it reads and gives the command for another project; it
  said only "No task yet".
- The task list on that page highlights the task as soon as it is clicked; it kept the last one until the checks ended.

## 1.8.0

MINOR. Every task has a ticket, and every commit starts with it. A task started before 1.8.0 may finish on a waiver it
already has, and its existing commits only warn (BR-009); its new commits need the prefix too.

- **The task's ticket cannot be waived; only its subtasks can (MAN-017).** `adlc tracker waive` works only with
  `--subtasks`, `task new --no-ticket` is refused, and approval `tracker_waiver` is gone. An existing GitHub issue or
  Jira item is linked after the person confirms it; if there is none, it is created on approval `create_tracker_item`.
- **A commit subject starts with the ticket, `<KEY>: <summary>`, like the PR title.** The hook refuses the commit
  itself (GRD-024), and the branch check refuses it before the push (BR-009). Until now the key could be anywhere in
  the subject and was read only after the commit existed.
- **A closed ticket is reopened on the person's yes before work goes on (MAN-017, TRK-003).** `adlc tracker link`
  and the new `adlc tracker state` record whether the ticket is open; a GitHub issue is read with `gh`, a Jira item takes
  `--state open|closed`. Nothing moves past INPUT_VALIDATION on a closed ticket. The person approves
  `reopen_tracker_item` (used once, for that ticket), the agent reopens it and records it open. On a no, another ticket
  is linked or created. `gh issue reopen` without the approval is refused (GRD-017).

## 1.7.0

MINOR. Fixes from two service consolidations (PMS, then hotlist and syncdata, into admin-services), ported from the
0.13.1 fixes that were never released, and the gaps they found. Prepared as 1.4.0 on a branch while develop released
its own 1.4.0 to 1.6.2, so it ships as 1.7.0 on top of them. Four rules are stricter: GRD-020 now also sees a script or a git command that
changes ADLC, GRD-023 refuses `tail -f /dev/null`, MAN-020 also covers `dco` and `branch_scope` before a push, and
GRD-003 refuses a commit and a push in one command. A service consolidation decides two more checklist items. Tasks
in progress continue; one past DESIGN does not need the new decisions until it reaches a CON-001 check again.

**DCO, the push and the PR's checks**

- **`dco` and `branch_scope` must have read the commit that is pushed (MAN-020).** Both ran while the task was in
  QUALITY_GATE, the commit was made in COMMIT_PR, and COMMIT_PR -> PR_CLOSEOUT accepted the old PASS: on
  ARCH-REVIEW-FIXES both were 34 minutes older than the pushed commit. That move now needs them at the current HEAD.
  The post-shell hook refreshes just these two after `git commit`, and `adlc gates refresh` in COMMIT_PR runs them on
  every template. A commit and a push in one command is refused (GRD-003): it was judged as a commit only.
- **`adlc dco --manifest <m>` needs no `--repo` or `--range`.** It checks the task's own commits, and counts per author the
  commits below the task base that GitHub's DCO check will also read (DCO-004, a WARN). An explicit `--range` that leaves
  out task commits is not recorded (DCO-006). More than ten findings of one rule are one line per rule, by author:
  admin-services#1398 gave 1,129 findings, and the agent wrote a `git log` loop that ran past 120 s to count them.
- **`adlc pr record` says why GitHub's DCO check failed.** PRR-004: the app could not judge the PR (it reads at most 250
  commits), so a maintainer sets the check. PRR-005: a sign-off is missing. The answer stays in `pr.dco`.
- **Only the checks the base branch requires decide `pr.ci_status`.** The guard always said "every required check", but any
  failing check blocked PR_CLOSEOUT. An optional failure is a WARN (PRR-006) and can still go to FAILURE_TRIAGE. A
  required check that never reported is named (PRR-007). When the required list is empty or unreadable, every check
  still decides.
- **BR-008 warns before the push that a PR would carry more than 250 commits.**
- **`gates refresh` keeps a PASS whose inputs have not changed (GAT-007).** It compares each checkout's HEAD, uncommitted
  content and upstream tip, the task's files, the manifest's input fields, `.adlc/`, the date and ADLC's own code. Any
  difference re-checks. `--force` and `--rerun` always check. A second `--all` on a real task went from 82 s to 32 s.

**Fast upgrades**

- **A version bump no longer walks the 21 states of a migration (I174).** New task type `dependency-upgrade-fast`, the
  start for every upgrade: plan, one approval, edit, build and unit tests, dependency scan, one review, commit and PR.
  No impact analysis, design, subtasks or second review. The diff decides whether a task may stay on it, not the
  agent: only build, CI, image and documentation files may change (UPG-001). `adlc upgrade classify` proves a change
  build-only (check, test and publish plugins, test-scoped dependencies, CI) or calls it runtime. A runtime change needs one
  smoke run of the module's system suite compared with the base (SYS-001, REG-007); `adlc upgrade baseline` finds an
  earlier run of the same base files to compare with. `adlc upgrade approve` writes the plan, base branch, commit and
  push approvals as one batch the person runs once; each is still used only where its gates pass. `adlc upgrade widen`
  moves a task to `dependency-upgrade` with its records and withdraws the plan, commit and push approvals. The Java 25
  upgrades changed a pom.xml and one CI file in most modules (about 55 lines) and took 33 to 113 minutes, about a third
  waiting for the person and a third in system tests. The smoke run stays because it found what the build did not: a
  commons version that no longer sent `residenceStatus` (JAVA25-PREREG).
- **A Java upgrade finds the jars left on the old Java (I175).** A jar built for Java 21 runs on Java 25, so a ref-impl
  and a dependency that were never migrated passed every build and test. `adlc upgrade deps --target 25` reads the
  class-file version of every jar Maven resolves, the package contains or the container downloads at start (`wget ... -O
  kernel-auth-adapter.jar`, which no Maven tree shows), and the Java of the image. The plan shows the gaps; at COMMIT_PR
  an own jar below the target (JLV-003), a jar newer than the image (JLV-002), an image below the target (JLV-007) or a
  version only installed locally (JLV-009) blocks, on both upgrade types. A person can accept an own jar with a ticket.
  An unread jar is NOT_RUN (JLV-005), and a jar loaded at run time must be declared in `.adlc/module.yaml` (JLV-006).
  Build and test records must come from the target JDK (JLV-008), and neighbouring checkouts that use the module on an
  older Java are listed (JLV-010). `hard_dependencies` are now checked for upgrades, not only features. Tasks started
  before 1.7.0 are not affected. Maven modules only.

**Evidence and gates**

- **A record goes stale only when one of its own inputs changes (I140).** A Maven build, unit or component record
  (`adlc run --kind build|unit|component -- mvn -f admin/pom.xml ...`) reads the module folder it builds, so a change
  outside it (an API-test rig YAML, a seed script, a chart) or to docs now leaves it valid (EVD-019, which names the
  files). Any `pom.xml` and `.mvn/` stay inputs, and a run of the whole repository or a system run is not scoped. A
  full-regression record (`adlc regression --out`) now stores `dirty_paths` and stays valid when only docs or task
  notes changed since it, as run records already did, so a docs-only fix round no longer forces both rigs to run again
  before COMMIT_PR (REG-007). When a record is stale, EVD-002 names the changed inputs. In SYNCDATA-INTO-ADMIN a
  two-line rig YAML edit and nine rounds of guide edits each re-ran the ~20 minute Maven chain. Older regression records
  without `dirty_paths` stay strict.

- **`adlc run --switched <file>` (B186, EVD-025).** A rig run that switches a tracked file for its length (the test
  gateway mapping `run-local-stack.sh gateway app` rewrites) had a tree digest no clean tree could match, so the
  system_tests gate refused every passing rig run as stale. The named file is left out of the digest; the record stores
  its staged blob at the start of the run, and checking the record needs the file back at that content. Only a tracked
  file outside any `src/` folder can be named. A branch change to the file must be staged before the run.
- **COMMIT_PR's base comparison follows renames (B187).** The practice findings that gate COMMIT_PR are matched with the
  base by rule and message, and the message starts with the file path, so code a task moved never matched its own base
  finding: 29 blocks on a module move. A finding in a moved file (`git diff -M`) now matches under the old path and is a
  WARN that names it. A changed finding, or the same finding in another file, still blocks.
- **CON-002 reads the newest record of each analysis (B182).** A superseded FAIL from an earlier milestone blocked although
  the latest record of the same analysis passed. Records are grouped by what they analysed (their inputs, without the
  decisions); a record of another module still counts on its own.
- **`adlc beans --decision <Type>[=<why>]` (B182).** A provider type that changed between the trees and has a recorded
  decision is INFO; without one it still blocks, and the message names the option.
- **A secrets allow-list edit keeps run records current (I115).** `.adlc/secrets-allow.txt` is read by the secrets gate
  when it runs, so it is left out of the tree digest; editing it no longer forces the build, the suite and Trivy again.
- **`fresh-review` summarises an oversized diff stat (B184).** A 1,975-file merge wrote 117,935 characters of
  `--stat` into the packet, which PKT-001 then refused. Past its share of half `packet_max_chars` the stat becomes the
  totals, the share per folder and the command for the full list.
- **STK-001 ignores OpenAPI display links (B185).** `openapi.info.license.url` and the contact, external-docs and
  terms-of-service links are shown in Swagger, not called. Server URLs and every other key still block.
- **Retire an incomplete approval (B170); `adlc ac remove` (I96); `mocks` skips the task folder, git and installed
  packages (B169); the task's Maven cache reads `~/.m2` through the read-only tail (B172); `ci-coverage` reads `mvn -f`
  and skips a module whose tests moved (B174).** First made for 1.0.1 (PR 184), ported here.
- **An incomplete exception can be retired too (B188).** A token_budget exception recorded through an older CLI had no
  scope; MAN-005 blocked every transition, named no command, and `approval remove --for gate_exception` looked only at
  approvals. It now moves incomplete exceptions of that action to `retired_exceptions` as well, and MAN-005 says whether
  the record is an approval or an exception, which gate, and the command. A complete record is never retired.

- **Committing the tested files keeps their records (B215).** A run record holds the git tree of what it tested
  (I155); when HEAD moved but the files are the same tree, the record stays valid (EVD-026 INFO), and a
  full-regression record now stores the tree too (REG-007). ARCH-REVIEW-FIXES committed the tested working tree and
  then re-ran the build, 4,414 unit tests, the component tests and both API rigs, about 45 minutes, for no file
  changed. A file changed or left out of the commit is still stale.
- **A test file that only gains tests needs no approval (I160).** In strict mode (refactor) an existing test file whose
  change only adds test methods, with their helpers and imports, between members, and no setup, fixture, extension or
  mock-bean wiring, is TIN-012 INFO, not TIN-005. After the freeze the same change is accepted without a test_change
  (TIN-011), and the freeze now keeps the accepted text of uncommitted tests as git blobs (`test_freeze.blobs`), so a
  later addition is compared with it. ARCH-REVIEW-FIXES asked the person for the same five files three times as the
  reviewers asked for more tests; any other edit, a changed expected value included, still needs a person.
- **A test renamed with the same body is a rename (B213).** TIN-013 INFO instead of TIN-001 BLOCK, for Java, JS and Go.
- **The repository's api-test exception is asked once (I159).** `adlc approval add --exception --gate
  deterministic_validation --scope <api-test path> --follow-up <ticket> --for-repo` also covers later tasks in the
  same task folder whose change touches nothing under that path (MAN-028 INFO names the task and follow-up); a task
  that changes it is asked again, and an edited record does not count. COV-011's remediation says so.

**Commands**

- **The person approves a plan once, budget included (I158).** `adlc budget estimate [--like <task>]... [--scale F]`
  sizes each remaining state's cap and the task total from what earlier tasks of the same type (or the ones named)
  really used, in their usage.json, scaled to this plan, and prints the lines to approve. `budget set` takes
  `--hot-state STATE=N` to raise one state's cap. `approval batch` now also runs `budget set` and `tracker waive`
  lines, each with its own checks, so the plan's approval, base branch, test changes, subtask waiver and budget are
  one command. The orchestrator asks once at the plan and does not stop mid-task for a budget the plan could have
  sized. Every consolidation and ARCH-REVIEW-FIXES stopped on a per-state budget after the work was done (3.76M
  against 1M, the full suite already green) and asked the person again; sized from SYNCDATA-INTO-ADMIN at 0.15, its
  implementation cap would have been 4M.
- **A refactor's baseline unit run is reused, not re-run, when another task already tested the same files (I155).**
  `adlc run` now records `tree`, the git tree id of exactly what it tested (committed, uncommitted and untracked
  files; built in a temporary index, so the real one is untouched). Entering IMPLEMENTATION without its own
  baseline-unit.json, a refactor or service consolidation takes the newest passing full unit run from any task in
  the workspace whose tree is the base commit's tree, or differs from it only in inert files, generated files, files
  outside the module folder the run builds, or files of a folder that was not a module of the run's pom (an old
  module deleted after the run). It is copied to evidence/baseline-unit.json with `reused_from` (BLN-002). A test
  filter (`-Dtest=`, `--tests`), switched files, or a record without `tree` is never reused, and any difference in
  a built file still needs a run. ARCH-REVIEW-FIXES had re-run the whole suite (20-30 minutes) on the commit
  SYNCDATA-INTO-ADMIN had just tested; that record predates `tree`, so the saving starts with runs from 1.7.0.
- **A review round is one small task, not one full pipeline per comment (I154).** New task type `review-round`: the
  comments of one review (a PR, an architect, a team lead) are collected with `adlc round add --comment <id> --summary
  <text> --class local|code|behaviour|design`, and the person runs `adlc round close --approver <name> --reason <why>`
  when the review is complete (a person decision under the guard, like `approval add`). Only then does the round leave
  IMPLEMENTATION_PLAN (RVR-001). It runs plan, code, unit tests, one review and the quality gate, and commits on the
  same PR: no impact analysis, design, test-case design, second review or full regression. A comment classed `design`
  is refused (RVR-003) and gets its own refactor or feature task; one classed `behaviour` needs system-tests evidence
  before COMMIT_PR, so the API rigs run only then; every comment is `adlc round resolve`d as fixed or replied before
  COMMIT_PR (RVR-004); a comment after the close goes in the next round (RVR-005). `adlc round plan` shows the steps
  and their typical minutes from the earlier tasks in the same folder before any work starts. Three architect comments
  on the syncdata merge had been opened as a refactor task, which walked impact analysis and design and was still
  writing its plan an hour later.
- **`adlc review-guide --repo <dir> --base <ref> --out <md> [--why <reasons.yaml>]` (I145).** Groups a change's
  files by content as moved unchanged, moved and edited, new, edited in place or deleted (GitHub shows a large move as
  added and deleted files, because git stops detecting renames past its limit), with lines added and removed, and a
  Why column filled from the agent's `path: reason` file. RVG-001 warns for each new or edited source file without a
  reason. The orchestrator writes it at COMMIT_PR and puts it in the PR description. After SYNCDATA-INTO-ADMIN's PR the
  person spent about 2.5 hours asking why each new class existed and which files had moved; on that commit it finds 257
  moved unchanged, 60 moved and edited, 75 new, 55 edited and 26 deleted.

- **`adlc creds merge --from-tracked <file> --key SRC[=DEST]`, and a per-person values file (I135).** A rig run on
  the local stack needed the stack's dev database password, which the repository already commits in its
  docker-compose.yml, yet the person had to copy it into a hand-made values file each time and run two `!` commands,
  because the agent must not handle it. `--from-tracked` takes the named keys from the file's committed content at
  HEAD, never the working copy (`- KEY=value` compose items and `KEY: value`, quotes removed), renames them
  (`POSTGRES_PASSWORD=postgres-password`), and prints names only, so the agent runs it with no step for the person. A
  task that edits the compose file is not blocked, and a value pasted into the working copy is never read; an untracked
  file is refused (CRD-005), so a real secret cannot pass as committed; a missing key blocks (CRD-006). With no source
  at all, merge reads `<ADLC_HOME or ~/.adlc>/creds/<repository>.properties`, the same from every worktree: the person
  makes it once for a real environment and every task reuses it; CRD-001 names that path when it is missing.
- **`adlc ac link --ac AC-n --test <id> [--kind unit|component|system] [--code <path>]` (I117).** The supported way to
  trace a criterion; the session that had none hand-edited the manifest. TRC-001/002/007/008 name it.
- **`adlc wait --file <log> --until <regex> --timeout <s> [--quiet <s>]` (I112).** Waits on a log from Python.
  `read -t 5 < <(tail -f /dev/null)` loops left 443 `tail.exe` running on Git Bash; GRD-023 refuses that form.
- **`--budget-limit` takes `140M` or `1.5G` (I111),** and says which format it expects.
- **`adlc budget set --per-subagent 1.5M --packet-max-chars 30k --approver <person> --reason <why>` (I118).** The person
  sets a task's usage limits (`per_state`, `per_subagent`, `context_warn`, `context_warn_1m`, `packet_max_chars`,
  `wall_min`); each change is kept in `usage.budget_changes` with who, why and the old value. A subagent or an agent
  name is refused. `per_task` stays a token_budget exception. A session with no such command wrote three Python scripts
  that edited `task-manifest.json` and had the person run them, around MAN-023. USE-007 and the skill now name it.
- **`adlc task worktree --id <id> --base <ref>` records an in-place task's base (I118):** `base_ref`, `baseline_commit`
  and the checked-out branch, after the person's base_branch approval. The schema now accepts `checkout_mode: in_place`,
  which `task worktree` itself wrote. `task worktree` and `task close` now update the manifest checksum when they write,
  so the next check no longer reports them as a hand edit (MAN-023).
- **Fewer approval round trips (I121).** `approval add --rule <id> --target a,b,c` records one approval per file with
  one reason (a consolidation's batch needed 12 TIN-005 lines). `adlc approval batch --id <task> --lines <file>
  --sha256 <first 12>` runs a stage's approval lines with one command: only `approval add|remove` lines for that task,
  no shell operators, each with every check it has alone; the file must match the sha256 the person was shown, the
  first failing line stops it, and `--from N` resumes. In a measured session, 58% of active time was waiting on the
  person; the skill now says to collect a batch's approvals and ask once, at its end.
- **One plan approval instead of a record per file (I127).** HOTLIST-INTO-ADMIN asked the person for about 53
  approval records; most repeated what the approved plan already said. `approval add --for plan --scope
  packets/IMPLEMENTATION_PLAN.md` copies `scope.approved_paths` as they stand (`covers`; a path added later is not
  covered). It grants the plan's helm, deploy, CI and `.adlc` entries that name an area on purpose (an exact file, or
  `<dir>/**` inside a sensitive tree; `admin/**` does not grant a Dockerfile under it) for SCP-002, GRD-004 and GRD-012.
  In the test freeze, a new test under its paths, a test moved under them that keeps every method and assertion, and a
  Java/JS/Go edit that only touches comments are accepted without a test_change (TIN-011, INFO). An edit to an accepted
  test, a weakened move and a test outside the plan are still TIN-009. A service-consolidation task gets its own budget
  (24M per task, 2.5M per state and per subagent, 16M for IMPLEMENTATION, 30k packets, from the three consolidations so
  far); a risk tier no longer lowers a number the task type raised. A task made with `--inherit` that links the same
  ticket keeps the source's subtasks waiver. The skill asks for one approval batch per state move.
- **`git rm` with a hyphenated path is not `rm -rf` (B192).** The guard took any `-...r` and `-...f` in the line as
  rm options, so `git rm .../kernel-syncdata-service/.../META-INF/MANIFEST.MF` (`-service`, `-inf`) and `git rm -f
  .../admin-service/...` were refused (GRD-002); one subagent went around it with a wildcard pathspec, and the person
  deleted a file by hand. The options are now the words of the `rm` command itself, and a git command's `rm` is git's.
  `rm -rf`, `rm -r -f`, `xargs rm -rf` and `bash -c "rm -rf ..."` are still refused.
- **A refusal is checked, not remembered (I130, I131).** After B192 refused `git rm -f`, a session briefed its agents
  to stop for `git rm -f` and hand it to the person. The guard was fixed within the same version, nothing said so, and
  the task sat idle two hours on a manual step nobody needed. The skill and the software-developer now say: before
  giving the person a command, or telling a subagent to stop for one, check it with `adlc guard --shell` and run it
  when it passes; a subagent stops only on an actual refusal, quoting the GRD message. Each session records a
  fingerprint of the guard, change-scope and test-freeze code (`$ADLC_HOME/sessions/<id>.rules`); when it changes
  mid-session, the next shell call's hook says once that earlier refusals may no longer apply.
- **The guard asks the person before the agent runs `approval remove`, `approval batch` or `budget set`,** as it
  already did for `approval add`.
- **PLN-001 (WARN): a plan that runs the full suite after most batches (I120).** Leaving IMPLEMENTATION_PLAN, two or
  more batches before the last that name a full test-suite run warn. The software-developer instructions now say: each
  batch's exit is its targeted and context tests; the full suite runs once after the last batch (unit_tests and
  full_regression read that run), and after a batch that changes shared code only. A consolidation plan ran the whole
  suite after every batch, 8-18 minutes each plus re-runs.
- **VER-005 names a newer copy outside the plugin cache (I119).** Every copy that runs records its root and version in
  `~/.adlc/copies.json` (or `$ADLC_HOME`). A copy warns, on each command and now at session start too, when a recorded
  copy that still exists is newer, and gives its `bin/adlc` path. A session had run the 0.10.0 plugin for a day while
  the 0.13 checkout sat on the same machine, and the cache-only check said nothing.

**Guards and limits**

- **A test_change counts by the file it names (B214).** `--target` now wins over a free-text `--scope` (kept as the
  record's `note`); a test_change whose scope is a sentence is refused (REC-001) instead of recorded and never
  honoured; and `approval add --rule TIN-009 --target <files>` records test_change records, since TIN-009 never reads
  approvals.yaml. In ARCH-REVIEW-FIXES a batch recorded both lines as PASS and cleared nothing.
- **GRD-004 reads a redirect for what it writes (B213).** `... --manifest <m> ... > $D/tin.txt` writes tin.txt, so it
  is no longer refused as a manifest write; a bare variable that may hold the manifest path still is.
- **Designs start from the simplest way, and keeping behaviour the same is a decision (I166).** An architect's
  review of a three-service merge found it over-built: wrappers to keep existing classes untouched, per-module error
  bodies and actuator aliases for paths nobody calls, audience code where the earlier merge used one config line,
  config solved in Java because the config repository was "separate, later", and moved code under new names. For a
  task started on 1.7.0, leaving IMPACT_ANALYSIS needs `## Prior art` (how the same change was done before here) and
  `## Other repositories` (each change for a config repo or shared library is the person's decision); leaving DESIGN
  needs `## Simplest option` (one row per mechanism: config only, then an edit in place, then a new class; a heavier
  choice says why, PRO-002), `## Kept at a cost` (each place where keeping behaviour exactly costs code is the
  person's decision, PRO-003) and, for a service consolidation, `## Settings of each service` (one key per service,
  its standalone default, no fallback chain). The architect, developer and both reviewers check proportion. Older
  tasks are not held to it.
- **ADLC's own files stay out of product PRs (I166).** `.adlc/` and `.claude/` added or edited in a 1.7.0 task's
  change is refused (SCP-008); they go in `.git/info/exclude`, and only an approval `ship_adlc_files` naming them,
  in a task of its own, ships them. Deleting them is allowed.
- **One line for a rig folder removed on purpose (B226).** REVIEW-ROUND-2 deleted the syncdata rig (agreed point C2):
  expected-result-diff gave 58 BLOCKs across 14 files, and an approval named one file only. A target ending in `/`
  now covers EXP-005/EXP-007 under a folder that is gone from the working tree (a live folder is never covered), and
  EXP-013 prints the one line per rule.
- **A worktree session does not switch the main session's task (B227).** `adlc resume` and `adlc task activate` in
  REVIEW-ROUND-3's and CONFIG-FILES-SPLIT's worktrees wrote the main checkout's `.adlc-work/active-task`, the file
  REVIEW-ROUND-2's session is guarded by. Inside a task worktree, resume leaves it alone, and activate is a no-op for
  the worktree's own task and refused for another.
- **Editing another file beside an `adlc manifest` command is not a manifest edit (B238).** `sed -i` on a packet and,
  on the next line, `adlc manifest <m> --to DESIGN --apply` were refused GRD-004. Plain shell lines are now checked one
  by one, and an `adlc` line names the manifest without writing it. A write to the manifest, directly, through a
  variable set to it, or from a script, still blocks.
- **ADLC on PATH is not a write into ADLC (B239).** `export PATH="<adlc>/bin:$PATH"` plus a script that rewrote the
  task's own packet was refused GRD-020. A PATH entry for ADLC's `bin` now counts as running adlc; a script that
  writes a file inside ADLC still blocks.
- **Two open tasks on the same work are named (I194).** At `task worktree`, at the plan approval and in `adlc status`,
  ADLC warns (TSK-015) about another open task with the same ticket or base commit whose approved paths overlap, or
  are not set yet, so the person decides their order before work starts.
- **Smoke and system runs ignore unit-test changes (B234).** They test the deployed stack, built from main code, and
  unit test sources and resources (`src/test/**`) are not in it. A unit-test or docs fix after the rigs no longer
  makes smoke and both rigs (~30 minutes) run again. A change under `src/main`, a POM or anything else still does.
- **A run that did not start says so (I193).** When `adlc run` was refused before starting, the record and log of the
  earlier run stayed under the same name, and a script read the old pass counts as the new run's. The result now
  starts `NOT STARTED: <record> and its log still hold the run of <time>` (EVD-028).
- **A docs edit keeps a run valid in a task with uncommitted work (B235).** Every file uncommitted at the run
  counted as changed forever, so seven guide edits after a passing suite, smoke and Helm made all three stale and
  the whole 35-minute run started again. A file still exactly as tested, or deleted then and still deleted, is now
  unchanged; a real change still makes the record stale.
- **A second repository gets its own base (B236).** `adlc paths base --repo <name> --commit <sha>` sets that
  `scope.repositories[]` entry, after checking the commit exists there. The task's `base_commit` is the primary
  repository's: a dependency repository such as mosip-config no longer diffs against the other checkout's commit.
  GAT-004's fix line names each repository.
- **Task worktrees get the module's local plugin settings (B237).** A module that enables `adlc@adlc-local` only in
  its untracked `.claude/settings.local.json` gave its worktrees no ADLC hooks at all: no guard ran, and REC-003
  refused every reviewer. The worktree setup now merges that file too, also for an existing worktree. `adlc status`
  warns (TSK-014) in a worktree where no ADLC plugin is enabled, and REC-003 names that cause.
- **A comment fix after a run keeps the run valid (I192).** Docs (`*.md`, `docs/**`) already left records valid; a
  Javadoc or comment fix in a `.java` file made the build and unit records stale, so a reviewer's wording fix cost a
  full suite. A file changed since the run only in comments and layout, against the content the run tested (the
  record's `tree`, or its commit for a file clean then), now leaves the record valid (EVD-019 "only comments ...").
  A new, deleted or Python file, or any code change, still makes it stale.
- **Maven in a task worktree skips git-commit-id by itself (I190).** CONFIG-FILES-SPLIT's two API rig builds failed
  in its worktree because the command left out `-Dmaven.gitcommitid.skip=true`; each session rediscovered it. `adlc
  run` adds the flag (EVD-027) when the command is Maven, the checkout is a linked worktree and a POM uses the plugin.
- **No offer to go around the gates; a defined catch-up path (I191).** CONFIG-FILES-SPLIT, with its code, unit suite
  and rigs done at INTAKE, offered the person a local commit "as-is, outside ADLC's gates". orchestrator.md now says
  the only choices are to clear a block or the person's exception, and names the catch-up path for work done ahead
  of its state: packets written from the change as built and said to be, the person's plan approval, then
  IMPLEMENTATION and `gates refresh`, which keeps runs on the same files.
- **A commit's checks read the commit, not the whole command (B233).** REVIEW-ROUND-3 ran `git commit -q -F
  msg.txt; ...; git status -sb` with a Co-Authored-By trailer in msg.txt: the `-sb` of git status counted as the
  commit's `-s` (GRD-005), and GRD-010 read only the command line. Both now read the `git commit` part and its
  `-F`/`--file` message, and a Signed-off-by line in that file counts as the sign-off.
- **Commits carry no Co-authored-by, said before the commit (I188).** REVIEW-ROUND-3 proposed a message ending in
  `Co-Authored-By: Claude ...` and asked the person whether to keep it; CONFIG-FILES-SPLIT committed one. The rule
  was only in principles.summary.md, and GRD-010 refuses it only afterwards. The session-start rails text, the
  `--next` preview into COMMIT_PR and the move into it (NXT-006) now say: `git commit -s`, no Co-authored-by, even
  when attribution guidance asks for one.
- **Targeted before full only when it can save a run (I189).** Each batch ends with its targeted tests. Before the
  full suite (after the last batch, or a batch that changes shared code), the targeted run comes first only when
  those tests have not passed on the latest edits and take under about a quarter of the suite's time: a failure
  then costs minutes instead of a second full run (CONFIG-FILES-SPLIT: 3 minutes caught an error before a 15-minute
  suite). A targeted run of tests that already passed is skipped (REVIEW-ROUND-2 spent 6 minutes on one).
- **The comments-only lane (I185).** REVIEW-ROUND-3 removed MPL headers from 572 files and still needed a
  full-suite waiver, two gate exceptions, an allow-list entry and a budget raised to 6M for two reviews of comments.
  `adlc comment-only` compares each changed file with the base after removing comments and layout (C-like `//` and
  `/* */` outside strings, XML `<!-- -->`, whole-line `#` and `--`). When every file is comments only (CMT-001), the
  build, unit, component and full-regression gates and the fresh-context review pass by that check; a new, deleted
  or renamed file, Python, or any code change leaves the normal workflow (CMT-002). CMT-003 gives a budget line
  when the task is sized for code.
- **A review round has one review (I187).** orchestrator.md listed the fresh-context reviewer in every code flow, so
  REVIEW-ROUND-2 ran one and REVIEW-ROUND-3 tried to move to FRESH_CONTEXT_REVIEW, which its workflow does not
  have. The delegation line now says so.
- **Independent steps run together (I186).** REVIEW-ROUND-2 waited about 45 minutes on steps that did not need each
  other: the confirming re-review waited for a 15-minute suite, a targeted run came just before the full run of
  the same tests, and FIX-001 was asked after the fixes. orchestrator.md 14c starts the code review and the full suite
  together once the diff is final, the fresh-context review as soon as the code review is recorded, runs the confirming re-review while the suite re-runs, skips the targeted run
  when a full one follows, and asks a step's approvals in one batch. Still one Maven run per checkout at a time.
- **A build record without a kind reads only its module (B232).** `adlc run --out evidence/build.json` wrote no
  `kind`, so I140's rule (a Maven run reads only the module it builds) never applied: REVIEW-ROUND-2's `.adlc/`
  files at the repository root made the build stale and it was rebuilt (5 minutes). The kind now comes from the
  record's or log's file name (build, unit, component) when it is missing.
- **No source change before IMPLEMENTATION (B229).** CONFIG-FILES-SPLIT edited 13 classes at INTAKE and
  REVIEW-ROUND-3 removed headers in 573 files at INPUT_VALIDATION, so the analysis and plan the person approves came
  after the code. GRD-024 now refuses a Write/Edit to a repository file, and reports a shell change once, while the
  task is before IMPLEMENTATION on its path. The task folder and `.adlc/` stay free, and test design states may
  change tests.
- **A command in the task's other repository keeps the rails (B230).** CONFIG-FILES-SPLIT cd'ed into `../mosip-config`
  (no `.adlc/`) and committed there at INTAKE with a Co-Authored-By trailer: the hook saw no module and allowed it.
  When the command's directory has no module but the session's project does, the project's task governs the call,
  so GRD-003 and GRD-010 apply.
- **A worktree task records a new base (B231).** REVIEW-ROUND-3's branch moved onto round 2's pushed commit while
  the task kept the old base, so test_integrity, deterministic validation and the secrets gate judged round 2's
  changes as round 3's: two exceptions and an allow-list entry. `adlc task worktree --id <task> --base <ref>` now
  works on an existing worktree: with the base_branch approval and the base an ancestor of the worktree's HEAD, it
  updates `baseline_commit` and keeps the old one in `base_history`.
- **Review rounds check test integrity, and a test_change counts (B228).** No gate of a review round ran
  test-integrity, and when the reviewer ran it by hand, 16 files the person had approved by test_change blocked again,
  so they were approved twice. `test_integrity` is now a required gate of review-round, and a test_change naming a
  file clears its TIN-001, TIN-003 and TIN-004 (TIN-005 still needs its own reason).
- **A deleted suite file does not crash testcase (B225).** REVIEW-ROUND-2 deleted the syncdata rig (an agreed point,
  `syncdataSuite.xml` with it) and `testcase` stopped with FileNotFoundError, NOT_RUN, so its gate needed an exception.
  A suite the profile lists that is gone is now skipped with SUITE-001 (WARN: remove it from `suite_files`).
- **VER-005 once, and not for a scratch copy (I178).** REVIEW-ROUND-2 printed the same "1.8.0 has run on this
  machine" line on every `adlc` call, and at the end it named the temp-folder worktree where an ADLC fix was being
  tested. A line is now said once per 12 hours (again when it changes), and a copy under the temp folder is neither
  recorded nor counted.
- **A review round's reviews read the round, not the branch (I180).** A review round fixes points in place on an
  existing branch, so it had no base commit: its fresh-review packet had no diff stat and each reviewer picked its own
  base (ARCH-REVIEW-FIXES' fresh-context review: 2.6M tokens). `round close` now records the commit it closed on; a
  task without one uses HEAD (not the branch's upstream, which was the old remote tip). The packet lists the agreed
  points and tells both reviewers to check each point's fix clause by clause in the round's diff, with code outside it
  a follow-up note.
- **Five gaps from the review round's fixing (B222, B223, B224, I176, I177).**
  - **B222:** an agent rewrote a frozen gate test with an inline `python - <<EOF ... open(p,'w')` script while no
    test_change named it, and nothing stopped it. GRD-023 now refuses, on Write/Edit and after every shell call, a
    change to an existing test in a refactor, consolidation or review-round task with no test_change naming it (a
    renamed test counts under its old name; wording in comments only is free).
  - **B223:** `approval add --for scope_change --target <file> --scope "<sentence>"` recorded PASS but granted
    nothing: --target was dropped and grants come from the scope's words. A scope_change now keeps --target as what
    it grants (the sentence becomes its note), and one that names no path is refused when it is recorded.
  - **B224:** `adlc guard --shell '<line>'`, the session's dry-run check of a ready line, raised the person-decision
    prompt and held the session 18 minutes. Its argument is text now, unless it runs a command itself.
  - **I176:** USE-011 stopped a running batch agent with no line to approve; the session wrote `--per_subagent`,
    which argparse refused, so the person's yes did nothing. USE-011 now prints the `budget set --per-subagent` line,
    and every `budget set` key also takes the underscore spelling.
  - **I177:** every batch agent ran 2-6x over per_subagent (2.4M, 1.2M, 3.0M against 500k). The usage report now
    keeps each agent's role (from Claude Code's agent meta file), and `adlc budget estimate` sizes per_subagent from
    the developer agents of comparable tasks (75th percentile x margin) in the plan's budget line.
- **Writing the person's batch lines is not a decision (B221).** `echo "adlc approval add ..." > batch.txt` raised the
  person-decision prompt, because the quoted text matched: the person was asked to allow a file write that looked
  like recording approvals, and the session waited 19 minutes on it. A quoted echo/printf/Write-Output argument is
  now text; it still prompts when the text runs (`$(...)` or a backtick inside it, or piped to a shell, eval,
  source or iex).
- **Four frictions from the review round (B216, B218, I161, I164).**
  - **B218:** GRD-004 refused a read-only `grep ... .gitignore .git/info/exclude 2>/dev/null` as an edit of the
    ignore files, because it saw any `>`. It now refuses only a write whose target is an ignore file (a redirect,
    `tee`, `sed -i`, Set-Content/Add-Content/Out-File, or a copy onto it).
  - **B216:** a move two calls after `/compact` was stopped again by USE-019 at 154k of 150k: the resume and the
    re-read files already sat near the cap. Within `compact_grace` (40,000) of the size right after the last compact
    the move goes on, and the stop names that size.
  - **I161:** a second session on the same checkout described a setting from HEAD that the running task had already
    removed. The session-start note now names any task between IMPLEMENTATION and COMMIT_PR and its uncommitted
    files, and asks the session to say whether it read HEAD or the working tree.
  - **I164:** a review point that needs a protected file changed had no batch line. `adlc exclude add --id <task>
    --pattern /.adlc/ --approver <person> --reason <why>` is the person's command (and an approval batch line): it
    records an `ignore_file_edit` approval, then appends the one pattern to the repository's `.git/info/exclude`.
- **A security repair hears about the role smoke with the waiver, not after it (I173).** When a refactor's repair
  touches security or exception handling and no passing 401/403 smoke is recorded, the MAN-012 carry-over line for
  system_tests/full_regression and `adlc regression-decision --waive` (RGD-005 WARN) now say that the move to
  COMMIT_PR will still need it, with the command: the person had waived the rigs and only then met MAN-024.
- **A role smoke can satisfy MAN-024, and the hand-over before a compact finishes (B219, B220).** MAN-024 looked for
  the text 401/403 in a smoke record, but an `adlc run` record holds the command and exit code, not the output, and
  the fix it printed (`--kind system`) was refused by EVD-020: a passing 16-check role smoke could never pass it. Now
  `adlc run --kind smoke --expect 401 --expect 403` records the codes the command asserts, and MAN-024 counts a
  passing record that names them (with --expect or on its command line); a failed or baseline run does not. The
  PreCompact hand-over ran the full transition check (136 s on a large task) under a 20 s limit and was cancelled; it
  now skips that check (1 s) and says to run `adlc task resume` after, and the limit is 60 s.
- **A review round's discussion is the person's time; the closed list drafts the plan (I169, I170).** Calls before
  the person's `round close`, in the states before the fixing, count as waiting, not against per_task: a 22-point
  discussion had used 5.7M of a 3M budget and every move and subagent was refused. `adlc round plan --write` drafts
  `packets/IMPLEMENTATION_PLAN.md` from the bound fix list (batches by class, fix, why, impacts, files, the test
  cadence), so a refused subagent cannot leave the round without a plan; the developer confirms files and tests.
- **A repair after PR_CLOSEOUT has its own allowance, and can carry its rig records (I171, I172).** A CI or review
  repair counts against `per_repair` (3,000,000, USE-022), not the finished task's total, for both the budget and the
  subagent reserve: a 5-line CI fix had waited for a budget exception before either review could start. Its stale
  system-test, component-test, branch-environment and regression gates (MAN-012) now print the line for the person
  to carry the earlier record over, when both reviewers give the repair runtime reach `none`; the reviewers now state
  it.
- **The fix list reads as agreed, and a long discussion compacts in time (I167, I168).** `round list` shows each
  agreed point's fix first; `round agree --summary <the point as agreed>` restates a point that changed in the
  discussion (bound by the close like the fix). Each round decision checks the session's context: over three
  quarters of context_warn it warns (RVR-011) that the points are saved and the person can /compact now, and the
  close says it is the moment before the plan. A 22-point round had reached 197k and stopped on USE-019 between the
  last point and the approval batch.
- **`adlc round defer --comment C5 --follow-up <task> --why <direction>` (I165).** A point agreed for its own task
  keeps the direction in the round and is listed in the handover, not only in an agent's memory.
- **`adlc pr record --pr <url>` reads the PR's state from GitHub (B217).** Nothing wrote the manifest's `pr` block,
  so a task whose CI failed could not leave PR_CLOSEOUT: PR_CLOSEOUT -> FAILURE_TRIAGE needs `pr.ci_status` FAIL. The
  command reads the url, title, head commit, every check (FAIL when one failed, PENDING while one runs, PASS otherwise,
  with the failing and running ones named) and the unresolved review threads with `gh`, and warns when CI ran on
  another commit than the checkout's HEAD (PRR-003). The refused move now names the command.
- **A review round discusses every point before fixing any (I163).** Each point is talked through with the person
  one at a time, with what else it touches (callers, tests, configuration, docs, the same pattern in other modules,
  noted with `--impact <area>` and `--file <path>`, and shown with the point), and goes on the fix list only when they agree: `adlc round agree --comment C1 --fix <what> --why
  <why>`, or `adlc round drop --why <why not>`; `adlc round list` shows the list so far. Points keep being added until
  the person says the discussion is done. `round close` (theirs) is refused while a point is undecided (RVR-008),
  shows the whole fix list and binds it, so a point changed after the close is refused (RVR-009); only agreed points
  are fixed, resolved and checked before COMMIT_PR. A round recorded before this has no decisions and counts as agreed.
- **`approval batch` also runs `round close` lines (I154),** so closing a review round goes in the plan's one batch.
- **The person's values file is given once (I162).** `adlc creds merge --from <file> --save --into <rig> --into
  <rig>` keeps it as `~/.adlc/creds/<repository>.properties` (CRD-007), so every later rig, rebuild and task merges
  with no source and the agent runs it; CRD-001 gives the one line with every `--into`.

- **GRD-002 refuses a printed secret, not prose about one (B195).** It refused any text where `secret`, `password`,
  `token` or `authorization` was followed by `:` or `=`: implementation review 11 could not save its report twice for
  "the callback secret: value not read", and a smoke script was refused for `curl -b "Authorization=$T"`. A value read
  from a variable or a command (`$T`, `$(tok)`), a `<placeholder>` or a `***` mask no longer counts. In text that `cat`
  or `tee` writes to a file, only a line shaped like a setting counts (`db.password=x`, `- token: x`,
  `export API_KEY=x`). `echo password=hunter2`, a literal bearer token and a settings line with a value are still
  refused.

- **GRD-020 sees scripts and git changes (B183).** A task session changed ADLC through `python fix.py` and a new branch
  there; only a direct Edit was refused. A script (file or inline) that names the ADLC root and writes, and a git command
  that changes it (`git -C <root>` or after `cd <root>`), are refused. Running `bin/adlc` or reading the root is not.
- **GRD-002 deploy rule (B181).** A helm/kubectl command that changes a cluster is matched as a command, outside quotes,
  so `helm template -f values-live.yaml` is no deploy; the environment word is read with its quotes, so
  `--kube-context "prod"` is refused as well.
- **USE-019 in a 1M-context session (I116).** `context_warn_1m` (400k) applies when `ADLC_CONTEXT_WINDOW` says 1M, the
  model id has `[1m]`, or a call already held more than 200k. A 200k session still compacts at `context_warn`.
- **Service consolidation (I109).** CON-001 also needs `local_stack_inventory` (each source stack's services, stubs, DB
  init and seeds, with keep / port / drop) and `test_baselines` (the recorded source test results the merged run is
  compared with).

## 1.6.2

PATCH. The MOSIP tools check accepts Java 21 or Java 25.

- **`adlc tools` accepts `check.expect` as a string or a list.** A capability still passes when the command output contains the expected text. A list passes when any entry is present, so one check can allow more than one JDK.
- The MOSIP pack `java21` check accepts `21` or `25`. Enable steps cover installing either JDK. A task can still set `JAVA_HOME` to the JDK that module needs.

## 1.6.1

PATCH. A Cursor reviewer subagent can record `design_readiness`, `plan_readiness` and `testcase_readiness`.

- **B169: the Cursor hook puts the subagent mark on the command.** `python -m adlc review record --review design_readiness` failed REC-003. The rewrite that sets `ADLC_SUBAGENT` and `ADLC_REVIEWER` ran only for Claude Code (`updatedInput` on Bash or PowerShell). Cursor's `beforeShellExecution` hook cannot change the command. `preToolUse` on `Shell` can, through `updated_input`. A Task subagent's hook input carries `parent_agent_id` (the parent session) and `conversation_id` (this subagent), not Claude's `agent_id`. An allowed `adlc` command from that subagent is now prefixed so the command's own process sees the mark. The reviewer id is `conversation_id`. The main session is never marked, and GRD-017 still refuses a main-session command that sets the variables. On Windows the prefix is PowerShell (`$env:ADLC_SUBAGENT`); elsewhere it is `export`.
- Cursor hook config (`adapters/cursor/hooks.json`, `templates/module-cursor/hooks.json`) gains a fail-closed `preToolUse` matcher `Shell` that runs the shell hook. A module that already committed `.cursor/hooks.json` needs that entry (adapter install `--sync`, or the same lines) or the rewrite never runs.
- The same mark means a Cursor Task subagent is covered by the checks Claude Code already applied (REC-003 can pass; APR-003, GRD-014 and GRD-015 refuse what they already refuse there).

## 1.6.0

MINOR. A performance hole in the change blocks review. Read-only gate checks also run together. Numbered 1.6.0 because 1.5.0 is the open context-notes release.

- A repository, jdbc, or entity-manager call added inside a `for`, `while`, or `forEach` blocks (ROB-008). The fix is to load the rows once before the loop. A person can approve that one line.
- An acceptance criterion that is an nfr and states a time or latency limit needs `code_refs` and a test whose result is PASS (TRC-002, TRC-011). An nfr that is not a speed limit still warns when it has no code link. The same limit written as an ordinary criterion blocks at acceptance review (REQ-008).
- Onboarding warns until `.adlc/module.yaml` names a person for commit, push, the pull request, and design (ONB-008).
- On Cursor, one chat lasts until fresh-context review. At each state boundary, compact or resume. `adlc usage` still stops the task when `wall_min` is passed (USE-015), including when the token finding is only USE-006.
- The GitHub workflow is `.github/workflows/adlc.yml`, the same text as `ci/adlc.yml`. It runs pytest, the frozen pack, adapter check, skill surface, and cold-start.
- A non-production deploy needs `packets/rollback.md` naming the environment, the steps, and the previous image or version to restore (`previous: <image:tag|version|commit>`, RLB-001). Leaving post-deployment needs a passing `evidence/post-deploy.json` from `adlc run` (PDT-001). Production deploy stays refused.
- A local-stack or branch-deployed system test needs an `http` or `https` URL for this branch (BEV-006). A prose plan does not pass. A released host still fails (BEV-004).
- Every state defaults to the strongest model (`opus`). Before a run, `adlc models set --state <STATE> --model <id>` writes that state's model in the module's `.adlc/models.yaml`. `adlc models` prints the table. `adlc status` prints the model for the current state. A state the file does not name stays `opus`. Risk L3 and L4 raise an unset state to `top`.
- `adlc gates refresh` runs read-only gates at the same time (up to four). A `--rerun` of a recorded build or unit suite stays one command at a time and finishes before those reads. `deterministic_validation` still runs after the checks it reads. Base and branch suites stay one after the other.

## 1.4.0

MINOR. A PASS records the ADLC that checked it. A required gate with no check in this module is named, and the move still stops.

- `adlc gates refresh` writes `checker_version` on each gate it records. At COMMIT_PR, a PASS on a bound or tree gate that was checked by an older minor version, or that has no version, does not count (MAN-020). `adlc gates refresh` runs it again. A later patch of the same minor version does not. `entry_hash` does not cover the version, so an older ADLC still accepts the record. The version is sealed separately; a seal that does not match is ignored at COMMIT_PR and is not a tampered gate (MAN-021). A copy that cannot read its own version does not accept the pass.
- For a module with `api-test/`, refresh cannot re-run `deterministic_validation`. A PASS whose commit is still HEAD keeps its result and gets the current checker version. A moved checkout is recorded NOT_RUN.
- A required gate that this module cannot run, and that no command or agent produces, is reported as having no check here (MAN-012). The move stops.

## 1.3.0

MINOR. A new task carries a handoff, and an exception stays as the person approved it. A task recorded before 1.3.0 is not held to the handoff.

- Leaving a state on a 1.3.0 task needs `packets/HANDOFF.md` with seven sections, naming the current state (HND-001). The first leave from INTAKE does not. `adlc status` prints that handoff and a facts block: repo, branch, approved paths, and the approvals on record (STS-004).
- An exception stores `bound_sha256`. A later edit of the fields that grant it does not apply until a person records it again. A record with no hash still applies.
- `.adlc/module.yaml` `frozen` globs refuse a write to a file that exists on the task's base commit (GRD-022). A file this branch added stays editable. Gate `frozen_file`, with the path in `scope`, is the way through.
- `adlc usage` counts whole-file reads and shell writes (USE-020, a warning). `adlc usage --ledger` sums `usage.json` across tasks: weighted tokens and model names, no message text (USE-021).
- `adlc housekeeping` lists a missing handoff, a finding with no later home, and a missing `usage.json`. At PR closeout the handoff blocks; the other two warn (CLS-001).
- `adlc ui` is optional. It opens a local screen on this machine and is not started by Cursor, Claude, hooks, or session start. It shows the task, what blocks the next move, and records an approval or a transition through the same commands. The screen uses the MOSIP mark, wave, and colors from the identity deck.
- `adlc queue add --jira <key-or-url>` creates one `bug-fix` task per Jira (`--fast` is `bug-fix-fast` when the cause is already confirmed). `adlc queue pr --url <pull-request>` stores that URL and `adlc queue next` makes the next bug current. A blocked bug is parked and the next one does not start (QUE-004). The queue does not approve commit, push, or the pull request, and it does not move a workflow state. Each bug gets `packets/REPO.md`. The first bug may run `adlc discover` once when `.adlc/development/local-context.md` is missing. Later bugs reuse that file and do not walk the repository again (QUE-008). A moved HEAD warns once so the note can be refreshed.

## 1.2.0

MINOR. A task can be split into units. A task that never plans units keeps the same path.

- `adlc slices plan` records units and their dependencies. `next` starts one ready unit. The first unit runs alone.
- After that unit is approved, `adlc slices pace --mode continue` moves on when dependencies are approved, or `--mode each` waits for `next` before every following unit.
- Three `revise` calls on the active unit, then `accept` takes it as it is (SLC-006).
- `finding` stores a note for another unit and does not spend a repair attempt (SLC-007).
- A new task stores a hash of the workflow. A later change warns (SLC-005) until `adlc slices accept-workflow`.
- `rewind --to STATE` clears gates owned by later states and moves those packets under `packets/superseded/`. It refuses a closed task, `FAILURE_TRIAGE`, and `S_ESCALATE`. `adlc slices reset` archives a started unit schedule so `plan` can replace it.
- `links` derives requirement, unit, and file edges from the packets into `packets/links.md`, one section at a time. `section` prints one heading.
- When a diff cannot be read inside a git repo, the secrets check scans tracked and untracked files (SLC-002). A directory that is not a git repo does not pass that scan.

## 1.1.0

MINOR. Five checks that make a pass harder to fake and a session harder to misuse. Tasks in progress keep
their recorded gates; the new commands are `adlc run-bind` and `adlc rehearse`.

- `adlc run` stores `log_sha256` of the log it captured. `adlc evidence` blocks when that hash does not match the log (EVD-024).
- `adlc run-bind` blocks a PASS on build, unit, component, system, or dependency-security that does not cite a bound passing run (RB-001). A stopped run does not count. A gate refresh file counts when it names such a run.
- `ADLC_ROLE=adversarial-twin` may add a new test and nothing else (GRD-021). It cannot edit an existing test. The role is `agents/qa/adversarial-twin.md`.
- A shell command that copies a payload out of the manifest's untrusted text, or `packets/untrusted.txt`, is refused (TNT-001). A `cat` heredoc body is data. A shared `&&` fragment is not a copy.
- `adlc observe <transcript> --scaffold <dir>` writes a failing test for each rule id that appears twice (OBS-003). It leaves a test file that is already there.
- `adlc rehearse` blocks when a hard dependency names a `contract` and `evidence/rehearsal-<sha>.json` is not a bound passing run of that contract (RHR-001).

## 1.0.0

MAJOR. Crewline is now the **ADLC Framework**. The name changes everywhere: the plugin, the folder, the CLI, the
Python package, environment variables, module and task folders, and the manifest field.

| Before | Now |
|---|---|
| plugin `crewline@mosip-labs`, folder `mosip-labs/crewline/` | plugin `adlc@mosip-labs`, folder `mosip-labs/adlc/` |
| `crewline <command>`, `python -m crewline` | `adlc <command>`, `python -m adlc` |
| agents and skills `crewline:<name>` | `adlc:<name>` |
| `.crewline/` in a module, `.crewline-work/` for tasks | `.adlc/`, `.adlc-work/` |
| `CREWLINE_*` environment variables (`CREWLINE=off`, `CREWLINE_TASKS`, ...) | `ADLC_*` (`ADLC=off`, `ADLC_TASKS`, ...) |
| hook `crewline_hook.py`, Cursor `.cursor/crewline.py` and `crewline.mdc` | `adlc_hook.py`, `.cursor/adlc.py`, `adlc.mdc` |
| manifest `crewline_version` | `adlc_version` |

No rule or gate changes.

### Tasks in progress

Finish open tasks on 0.13.0, or move them over:

1. Install the plugin again: `/plugin install adlc@mosip-labs`, and disable `crewline@mosip-labs`.
2. In each module, rename `.crewline/` to `.adlc/` and re-run the adapter install (`--sync`) so hooks and Cursor rules
   point at `adlc`.
3. Rename the task folder `.crewline-work/` to `.adlc-work/`, and `crewline_version` to `adlc_version` in each
   `task-manifest.yaml`.
4. Rename any `CREWLINE_*` variables set in your shell or CI to `ADLC_*`.

## 0.13.0

MINOR. `service-consolidation` now proves at least what `refactor` proves. Found when it was picked for the PMS →
admin-service merge (admin-services #1384).

### Tasks in progress

A `service-consolidation` task started before 0.13.0 now follows the refactor path and gates. Tell the user. These can
refuse a move that 0.12.0 allowed:

- The template requires refactor's gates: design, build, unit, diff coverage, component, coding standards,
  robustness, strict test integrity, system tests, branch environment and defect reports. Its path adds
  UNIT_INTEGRATION_TEST, FRESH_CONTEXT_REVIEW, SYSTEM_TEST_EXECUTION, FAILURE_TRIAGE and KNOWLEDGE_UPDATE.
  IMPLEMENTATION needs `test_plan.environment` (B149).
- `system_tests` and `full_regression` can no longer be NOT_APPLICABLE without an attributed exception (MAN-015,
  B150). Before this, `full_regression` NOT_APPLICABLE passed COMMIT_PR, and REG-007 skipped consolidations.
- A consolidation is behaviour-preserving everywhere a refactor is: `test_integrity` runs strict, IMPLEMENTATION
  needs `evidence/baseline-unit.json` (BLN-001), INPUT_VALIDATION needs behaviour ACs (REQ-007), and the
  role-negative smoke check applies.
- CON-001 is checked when leaving DESIGN, not only at COMMIT_PR. The checklist adds `local_run` (I63).
- CON-002 (new): IMPLEMENTATION_REVIEW and COMMIT_PR need `evidence/compatibility*.json`, `config-merge*.json` and
  `beans*.json`, and the last two must PASS. `adlc config-merge`, `beans` and `mocks` take `--out` (I63).
- LRN-001 / LRN-002 (new, any task type): when a person's `local_run` decision asks for a local run, COMMIT_PR needs
  a passing `evidence/local-run*.json` from `adlc run --kind local-run` at the current HEAD, and `adlc mocks`
  clean on each task repository. A decision of "not needed" (or no, n/a, skip) turns the check off (I64).

### Fixes

- **B151: a GitHub tracker link sets `tracker.system`.** `task new --tracker-url <github issue>` wrote `key: "1384"`
  with no system, and `tracker link` never set one either. MAN-017 then blocked INTAKE → INPUT_VALIDATION, and the
  only way round it was a hand edit of the manifest, which MAN-023 reports as tampering. Both commands now work out
  the system from the URL (`github.com/<owner>/<repo>/issues|pull/N` gives `owner/repo#N`, a Jira `/browse/KEY-1`
  gives the key). `tracker link --system github|jira` sets it explicitly. A key that does not fit its system is
  refused (REC-001). **Tasks in progress:** a task stuck on that MAN-017 runs `adlc tracker link --url <issue url>
  --approver <person>`; the bare key is rewritten as `owner/repo#N`, and `#N` still matches commit and PR titles.
- **B152: a refactor or consolidation must record behaviour ACs before IMPACT_ANALYSIS.** REQ-007 ran only as the
  `requirement_clarity` gate. Its IMPACT_ANALYSIS guard is skipped when ACCEPTANCE_REVIEW is not on the path, which
  is true for both types, so a task could leave INPUT_VALIDATION with no acceptance criteria. Leaving
  INPUT_VALIDATION now runs the check. **Tasks in progress** at INPUT_VALIDATION record the ACs with `adlc ac add`
  first (stricter: MINOR, in this release).
- **B153: a subagent that handed back is finished at once.** USE-011 treated a subagent as running until it had been
  silent for 30 minutes, so `usage` right after a hand-back blocked on an overrun nobody can undo, and the orchestrator
  told the person only split or abort would clear it. A hand-back (`[Subagent hand-back]`) or a completed, failed or
  stopped task notification in the main transcript now marks it finished (USE-011 WARN), unless it made calls after.
- **I70: the skill text agreed with the operating prompt on who runs `approval add`.** SKILL.md still said "the person
  runs `approval add` from their terminal", so a session that started on 0.10.0 refused a command the person had pasted
  and sent it back to be typed with `!`. The agent runs it from the main session after the person's yes; the hook asks
  them to Allow the exact command.
- **I66/I71: a version change mid-task names the files to re-read.** The SessionStart hook and MAN-016 said "read
  CHANGELOG.md" with no path, and nothing said the operating prompt had changed. A resumed session kept the 0.10.0
  prompt it read at INTAKE (that is how I70 happened) and looked for a CHANGELOG in a plugin-cache folder that did not
  exist. Both now name the running copy's `core/operating-prompt.md`, to re-read, and its `CHANGELOG.md`.
- **B155: `packet submit` refuses a packet over `packet_max_chars` (USE-007).** The impact analyst submitted a
  35,842-char packet (cap 20,000) with PASS. USE-007 caught it only at the next `usage`, after the analyst's context was
  gone, so the orchestrator planned a second agent just to trim it. Submit now blocks and says to move the detailed
  facts to `packets/FACTS.md`, which the next agents read and which is outside the cap.
- **B154: USE-013 asks for `/compact` only for the main session's context.** It took the highest peak of any agent,
  so a subagent's 281k context told the main session to compact. A subagent's peak stays USE-012.
- **B156: `approval add --exception --gate <g>` no longer needs `--for`.** Without it the command failed with
  `'' is not a workflow approval`, and the README's own token_budget example left `--for` out. An exception implies
  `--for gate_exception` and scope `<g>`; a plain approval with no `--for` now says to pass it.
- **B157: `decision add` after `decision reopen` marks the decision open again.** It kept `status: reopened`
  although the person had decided again.
- **I68: `ac amend` restates an acceptance criterion the person changed.** `ac add` refused an existing id, so a
  reworded criterion became a near-duplicate (AC-4 / AC-8), and a target design showed impossible (AC-9 startup) had
  no way to change. `adlc ac amend --ac <id> --text <t> --by <person> --reason <r>` keeps the old text in
  `amended[]`.
- **I72: `decision add/reopen` and `ac amend` are person decisions (APR-003).** The orchestrator recorded
  `decision add --by <person>` itself, once with design detail the person had not decided. The hook now asks the
  person to Allow these commands like `approval add`; the operating prompt says to record only what they said.
  **Tasks in progress:** recording a decision now shows a permission prompt.
- **B158: packet size counts only `<STATE>-*.md` in that exact case.** On Windows `DESIGN-*.md` also matched the
  designers' working `design-part-*.md` files, so `packet submit` (USE-007) and PKT-001 refused a 17,655-char
  DESIGN.md as 40,321 chars.
- **I73: `--next` says who records a review gate.** `NOT gate design_readiness eq 'PASS'` gave no way forward, and
  the orchestrator read ADLC Framework's source to find one. The line now names the approval it needs first, the agent
  that records it, and the `review record` command.
- **I74: `approval list` shows what is recorded.** It printed only open requests, so after the person said "approved,
  recorded", the orchestrator searched the manifest JSON and the audit log to find that nothing had been saved. It now
  lists each recorded approval and exception, with who recorded it and when.
- **I75: the PreCompact resume note names a wait mark only while the task is waiting on it.** It repeated
  `wait: tracker.system for #1384` from INTAKE at every compact in DESIGN.
- **B159: a unit run that exits 0 without running tests is refused (EVD-022).** Under Git Bash, `cmd /c "mvn …"`
  became an interactive `cmd` that printed its banner and exited 0 in one second. The record looked like a passing
  `baseline-unit.json`, and BLN-001 would have accepted it; the orchestrator caught it only because it was fast.
  A unit run now stores `cases` from the Maven `Tests run:` line or the kept Surefire reports and blocks when none ran;
  BLN-001 refuses a baseline with 0 tests; a record made before this fix has no `cases`, so BLN-001 counts its log
  (no re-run needed).
- **B160: USE-012 and USE-013 use the main session's context now, not its peak before `/compact`.** After a compact,
  `usage` still said "context reached 160,341 … /compact", and each transition would have asked again.
- **B161: `adlc status` takes `--id`, `--manifest` or a manifest path.** `status --id X` was refused, and
  `status <manifest path>` reported an in-progress task as "(closed, no active task)".
- **I76: `plan_readiness` has an owner.** No contract said who writes the plan or records the gate, and the
  orchestrator grepped ADLC Framework's source for it. The software-developer writes `packets/IMPLEMENTATION_PLAN.md` and
  records `plan_readiness`; `--next` (I73) and `gates refresh` name it.
- **I77: `--help` on a decision command needs no Allow.** `adlc approval add --help` showed the person the APR-003
  prompt for a command that records nothing.
- **I78: `--next` says how to clear what it lists.** A missing approval names its `approval add` command, and a
  blocking finding carries its remediation (e.g. MAN-018 → `tracker waive --subtasks`). Before, the orchestrator
  grepped ADLC Framework's source for the MAN-018 waiver and the `base_branch` scope format.
- **I79: `gates refresh` names the command behind a deterministic gate.** It said `repo_ready` had "no single
  command", although `adlc branch` stamps it.
- **I80: the software-developer contract names `adlc service` for a service it runs.** The step 0 agent timed
  cold starts with its own PowerShell scripts, `sleep` polling loops and killing java processes. `adlc service
  start --ready-url` already reports `ready_s`, the cold-start time. `approval add --exception` now prints the gate
  (`exception token_budget`), not `gate_exception`.
- **B162: a service-consolidation needs the dependency-security record.** A merge moves Spring Boot, springdoc and
  kernel versions in the poms, and the developer contract already asked for the scan, but the workflow did not
  require `dependency_security` and DEPSEC-001 did not check consolidation tasks. Both now do.
- **I82: `adlc deps compare` and a rule for a module with no scanner.** The gate asks for "no new HIGH/CRITICAL
  finding", which needs the base. `deps compare --base <json> --branch <json>` reads Trivy, OWASP dependency-check
  or osv-scanner JSON and blocks (DEP-011) only on a HIGH/CRITICAL finding the base scan does not have. When the
  module names no scanner, the agent asks the person once and records the choice in the task `packets/FACTS.md`;
  writing it into `.adlc/development/local-context.md` is a module change and needs a `scope_change`. `trivy` counts as a recorded scanner (ONB-009).
- **I83: a killed `adlc run` takes its process tree with it.** Claude Code stopped a background unit run on low
  memory; `mvn` and its surefire fork (3.8 GB) kept running with 328 MB free. On Windows the run's job object is now
  kill-on-close while the command runs, and a run with no `--timeout`/`--stall`/`--fail-on` is in a job too. A normal
  exit clears the flag first, so a stack the command starts on purpose still outlives it (B129).
- **B163: `diff-coverage` honours the module's JaCoCo excludes.** PMS leaves `**/config/**` out of JaCoCo
  (pom.xml:326, the same as its Sonar rule), so every changed config class was DCV-002 "not in any coverage report"
  and needed a gate exception. The excludes of a `jacoco-maven-plugin` in the poms between the file and the root,
  read at the base commit, now give DCV-006 (INFO, not measured). An exclude the branch adds does not count.
- **I85: a task session does not change ADLC Framework (GRD-020), and the operating prompt says how to handle an ADLC Framework
  block (section L).** While watching PMS-INTO-ADMIN, ADLC Framework fixes landed in the checkout the task ran from, so the
  rules changed under a running task. The guard now refuses a Write/Edit, a redirect, `tee`, `sed -i`, `cp` or `mv`
  into the ADLC Framework checkout or `CLAUDE_PLUGIN_ROOT` from a session with an active task, unless that session itself
  works in the ADLC Framework checkout. Section L sorts a block into right (fix the product or get the named approval),
  wrong (the person records a gate exception for this task; the bug is reported) or missing (ask once, record it in
  FACTS.md). An ADLC Framework fix is its own PR, with a test that the real problem still blocks when the fix relaxes a
  check, and it reaches a running task only through `adlc version --ack`. Tightens.
- **I86: `adlc observe` and the `/adlc:observe` skill, the watcher as its own session.** Watching
  PMS-INTO-ADMIN took ad-hoc transcript scripts and a hand-written monitor. A subagent inside the work session was
  ruled out: it would spend the task's token budget, the orchestrator could act on its findings mid-task, and it ends
  when the work session compacts or hits a limit. `adlc observe <session>` prints the turns since the last mark
  (kept in `~/.adlc/observe/`) with signals first; `--follow` prints a line each time new turns go quiet (a Monitor
  command); `--start` prints the command that opens the watcher in the ADLC Framework checkout. skills/observe/SKILL.md is
  the loop: sort each signal with operating prompt L, fix with a test, sign off, push, tell the person what to answer.
- **B165: `approval add --for test_change --target <file>` records the file.** TIN-009's own remediation says
  `--target`, but the command read only `--scope`, so PMS-INTO-ADMIN's approval was saved with an empty scope that
  TIN-009 never honours. `--target` now fills an empty `--scope`, and a test_change with no file is refused (REC-001).
  Tightens. **Tasks in progress:** an earlier test_change with an empty scope covers nothing; re-record it with
  `--target <file>`.
- **I87: TIN-005 names the approval that clears it.** The strict block had no remediation, so the agent read
  `test_integrity.py` to find that `approval add --rule TIN-005 --target <file>` clears it and a test_change does not.
  The finding now says so.
- **B164: DCV-002 says how to measure another module's files.** `diff-coverage` with the admin `--jacoco` gave 38
  DCV-002 on `pms/partner` files that only PMS's report covers, with no hint. The remediation now names the module:
  pass a `--jacoco` directory that also holds its report, or measure one module at a time with
  `--include '<module>/**'`. The file still blocks until it is measured.
- **I88: `adlc observe` from its first real run.** On PMS-INTO-ADMIN the question to the person (2,300 chars) was
  cut at 1,500, and a subagent that failed on a usage limit and the agent reading `test_integrity.py` were not
  signals. A question is now printed whole; `status>failed<`, a usage limit and `source <file>.py` (the agent opened
  ADLC Framework's own code: a message or `--next` did not say what to run) are signals; OBS-002 counts the questions. The
  skill orients from a recent line rather than line 1 and says how to read a cut turn.
- **I89: test-integrity says when it froze the tests (TIN-010, INFO).** The first clean pass writes
  `scope.test_freeze`, after which every new, changed or deleted test is TIN-009, but the output said only PASS.
  PMS-INTO-ADMIN read `_freeze`'s source to learn that 217 files were frozen. The pass now reports the count and the
  `approval add --for test_change --target <file>` that a later test change needs.
- **B166: `observe --follow` wakes on a new turn, not on any new line.** A running subagent writes
  `data-flow-records` and `queue-operation` lines into the main transcript, so the watcher's Monitor fired every
  minute or two with "1 new lines" and nothing to read. It now fires only when a user or assistant turn arrived after
  the last wake, and says how many.
- **B167: a test_change approval covers the change it was given for, not every later one.** After the freeze, an
  approval named only the file and was never used up, so one yes covered every later edit to that test for the rest
  of the task. test-integrity now accepts an approved change at its next run: it re-freezes that file's hash, marks
  the approval used (`consumed_by`, `consumed_digest`) and reports TIN-010. A further edit or removal is TIN-009
  again. Tightens. **Tasks in progress:** ask for test approvals once a batch's tests are final; an approval given
  earlier is used up by the first test-integrity run that sees the file changed.
- **I90: USE-007 on FACTS.md says to condense it.** The packet advice ("send ACs + FAIL findings, not the repo") did
  not fit the running fact sheet. It now says to keep the file:line facts the remaining batches need and drop facts
  of finished batches. It still blocks.
- **I91: one `approval add --for test_change` for a batch of test files.** PMS-INTO-ADMIN asked for 7 commands, so
  7 Allow prompts, for one batch's tests. `--target a,b,c` now writes one record per file in one command; each is
  still used up by its own change (B167), and a target with no file is still refused.
- **B168: the unit gate needs the whole suite (EVD-023).** unit_tests took the newest `unit*.json` per repository and
  checked only its exit code and that some tests ran. PMS-INTO-ADMIN recorded targeted runs as `unit-b11.json` and
  `unit-b12.json` (35 and 47 tests, exit 0) against a 3,308-test baseline for twelve batches; the first full run then
  found 119 failures the targeted runs had skipped. A passing targeted record, if newest, satisfied the gate. Now,
  when `baseline-unit.json` exists for the repository, a unit record that ran fewer tests blocks, and the remediation
  names the baseline's command and how to keep a targeted run out of the gate (`targeted-<batch>.json`, no
  `--kind unit`). `case_counts` also sums the per-module Maven summaries: it took the largest single line, which was
  one module (2,202 of 3,308). Maven's summaries also win over the kept XML reports, which missed modules (the
  full run recorded `cases.total` 2,993 against 3,437 in its log); a log with no Maven summary still counts the XML.
  Tightens. **Tasks in progress:** the unit gate blocks until a full-suite record is the
  newest.
- **I93: the test freeze does not bend product code.** In PMS-INTO-ADMIN batch 14, two accepted tests' own limits
  (one pins the exact CSRF-ignore list, one scans every PMS class on a classpath without the auth adapter) led the
  developer to keep them unchanged with reflection into Spring's `LogoutFilter` and a runtime-generated subclass of the
  adapter's `TokenHolder`. Operating prompt E and the software-developer's stop list now say: bring the person the
  test edit and why; a workaround that exists only to keep a test unchanged is not a fix. Prompt E also says a
  test_change approval covers one change (B167).

## 0.12.0

MINOR. Everything since 0.11.0, from the partner-management-services runs (MOSIP-45850, MOSIP-45836, MOSIP-45835, T3).
These fixes ran on the fork as pre-release builds numbered 0.11.1 to 0.28.1; a task that recorded one of those as
`adlc_version` reads this whole entry.

### Tasks in progress

Tasks continue. Read this entry, and tell the user what changes for their task. These can refuse a move that 0.11.0
allowed:

- A third return to the same state needs the person's decision (LOOP-002). A review with accepted findings is
  PASS_WITH_LIMITATIONS. DEF-001, REC-006 and EVD-020 are new.
- The token budget and the compact limit are enforced (USE-019: compact past 150k before PR_CLOSEOUT).
- A shell heredoc is checked like any other write. A stack started through a wrapper script is checked too.
- DEP-003 blocks: re-run `adlc testcase` and fix what it names.
- GRD-017 is stricter (ADLC_REVIEWER). GRD-018 and GRD-019 are new: a task evidence record is written only by
  `adlc run`.
- SYS-006 and TRI-001 / TRI-002 are new. Repair attempts count against the cap. EXP-012 is new (WARN).
- MAN-025 is stricter: both code reviews must be of the current tree. `approval add --rule` refuses an agent's name as
  approver (MAN-010).
- BR-002 is cleared only by a person's `approval add --for foreign_commit`. `--allow` alone no longer clears it.
- A unit or component run that ignores or skips test failures blocks its gate (EVD-021): re-record it without the
  flag. EVD-013 now also counts records written without a `.json` suffix.
- An exception or approval copied from another task (`inherited_from`), other than `base_branch` approvals and the
  `worktree` exception, is ignored (INH-001 WARN): the task needs its own gate runs or a new exception.
- A subagent running a person's decision command (`decide --apply`, `approval add`, `tracker link`, `limitation add`)
  is refused by the hook (APR-003).

Most other changes refuse less. A task blocked only by a finished subagent's overrun, by findings already on its base,
or by a committed sibling task waiting for a push can continue (`adlc gates refresh`, or `adlc task activate`).

### Changes

- **B143: `gates refresh` keeps a task's PASS when the checkout holds work that is not the task's (GAT-006 WARN).**
  `gates refresh --all` on T3 (PR_CLOSEOUT, committed) and MOSIP-45850 (COMMIT_PR) read the shared checkout that held
  MOSIP-45835's work, and overwrote their PASS records with 587 change_scope BLOCKs. A recorded PASS is now kept, with
  GAT-006 naming why, when the task is past COMMIT_PR and the checkout has uncommitted files, or when commits after the
  recorded PASS carry none of the task's keys (or HEAD left the recorded commit). On the task's own tree a regression
  is still recorded.
- **B148: `adlc tracker link --title "<ticket title>"` records `tracker.title`.** MOSIP-45835 kept T3's title
  copied from its manifest and no command wrote it. A re-link with only `--title` keeps the key and URL. Linking a
  different key drops the old title.
- **B139: the operating prompt says a long run starts from the main session as a background command.** A subagent
  does not get the completion notification, so a 20-minute suite run from a subagent was polled or given up.
- **B138: a second `adlc fresh-review` keeps the first round.** After MOSIP-45835's repairs, the re-run
  overwrote `packets/FRESH_CONTEXT_REVIEW.md`, and with it the first round's F-1..F-5 and the reviewer's notes. The
  previous packet is now kept under `packets/history/FRESH_CONTEXT_REVIEW-<time>.md`. The new packet still starts
  clean, without earlier conclusions, so the new reviewer's context stays fresh.
- **B140: COMMIT_PR checks compare with the task's base.** `_repo_base` read only `baseline_commit` or a top-level
  `base`, but tasks record `scope.base_commit`. On MOSIP-45835 no base was found, so the move to COMMIT_PR blocked
  on every finding already present at the base: ROLE-001 with about 120 keys, AUTH-002, and TST-001 on 7 untouched
  tests. With the base found, those become WARN "already on base". Only findings the task introduces block.
- **B141: FIX-001 asks for a red-then-green proof only for code-review fixes.** Before, it counted the design and
  plan readiness findings (DR-1..DR-12, PR-1..PR-10), which are fixed in packets and have no pre-fix failing run, and
  their `open` MINOR rows. It now reads implementation_review, fresh_context_review and security_review.
- **B142: REG-008 accepts the regression of a kept suite report.** `adlc regression` reads the copy a suite run
  keeps under `<task>/evidence/reports/<run>/`. REG-008 counted only a candidate inside the suite folder (`api-test/`),
  so MOSIP-45835's PASS regression of its `./run-local.sh test` api-test run blocked COMMIT_PR. A kept copy now counts
  when `evidence/<run>.json` kept it and that run ran the module's suite (`ran_in`, B127). The commit must still match.
- **B144: staging a reported change does not report it again.** The guard remembers each reported change, but it
  used git's raw status code. `git add` turns ` M` into `M ` and `??` into `A `, so staging MOSIP-45835's commit
  B re-raised GRD-012 on two files that had been reported and reviewed long before. A change is now remembered by
  its kind: added, modified, deleted or renamed. Rows saved in the old format are still read.
- **B145: a foreign commit on the task branch needs the person's approval.** `adlc branch --allow <sha>` was a
  plain argument any agent could pass, and it was never kept, so the next `gates refresh` failed BR-002 again.
  With `--manifest`, a commit outside the task's keys now counts only when `approval add --for foreign_commit
  --scope <sha>` names it. `gates refresh` reads the same approvals. An unapproved `--allow` is ignored (BR-006
  INFO). The BR-002 fix line names the approval. Without a manifest, `--allow` works as before.
- **B146: the first command after `/compact` is judged on the compacted context.** The guard runs before the
  command's own message is written, so the newest usage line in the transcript was still the one from before the
  compact. MOSIP-45835's push was refused at "152,480 tokens" right after the person compacted to about 64k. A
  compact boundary newer than the last usage now counts as a fresh context.
- **B147: the branch check says when the base is not on the upstream branch (BR-007 WARN).** MOSIP-45835's base
  `8b1fd913` was a local commit that `mosip:microservice-merge` never had. Every check passed, and the PR turned
  out to carry 7 commits and 748 files: other tasks and the ADLC Framework onboarding. BR-007 lists the commits below the
  base that a PR would also carry, before the push and the PR.
- **B137: `adlc branch --upstream` records the base branch.** No command wrote `scope.repositories[].base_branch`,
  so `branch_scope` was NOT_RUN on every `gates refresh`, and the MOSIP-45835 session asked the person to hand-edit
  the manifest. `adlc branch --manifest <m> --upstream <remote>/<branch>` now keeps `base_branch` and
  `upstream_remote` on the repository entry when they are not set. A different value already recorded stays
  (REC-007 WARN): a new base is a decision, not a side effect of a check. The NOT_RUN message names the command.
- **B136: a decide file's `rules: - rule: TIN-009` records the test_change approval it means.** An approvals.yaml
  rule never clears TIN-009, so MOSIP-45835 applied two such rules, saw `decide: PASS`, and test_integrity still
  blocked. The file is the person's decision either way. Other rules are unchanged.
- **B135: a blocking gate says what blocks it.** On MOSIP-45835, `gates refresh` printed `test_integrity: FAIL ...
  (TIN-009)` with the fix line "fix it, or a human records an exception", so the session re-ran the 80 s refresh
  twice to find the files. GAT-002 now lists up to three open blocking findings (rule, path, message), carries their
  own fix lines, and names the saved gate record. TIN-009 now has a fix line of its own: `adlc approval add --for
  test_change --target <path> --reason "<why>" --approver <person>`.
- **B129: a `adlc run` stop takes every process the run started.** A `--stall` stop on MOSIP-45835 killed only
  the top process. Git Bash children lose their Windows parent link, so `taskkill /T` missed `bash -> run-local.sh
  -> docker compose down -v`, and the orphan held compose until the next run's `stop --purge` hung. A watched run now
  starts suspended inside a Windows Job Object (a process group elsewhere), and a stall, timeout or `--fail-on` stop
  ends the whole job. The job does not kill on close, so services a command starts on purpose (`run-local.sh start`)
  still outlive a normal exit.
- **B131: a fresh-context review of older code does not carry the task on (MAN-025).** MOSIP-45835 went back to
  IMPLEMENTATION twice for repairs. Each time implementation_review was recorded again, but the walk passed through
  FRESH_CONTEXT_REVIEW in one second on the fresh-context verdict and packet from before both repairs. MAN-025 checked
  only implementation_review, and only at COMMIT_PR. It now checks both code reviews against the commit and worktree
  digest they were recorded on, when leaving FRESH_CONTEXT_REVIEW and at COMMIT_PR. Fix: `adlc fresh-review`,
  then a new-context reviewer records `fresh_context_review` again.
- **B132: `adlc regression` reads a run record.** `--baseline evidence/system-tests-base.json --candidate
  evidence/system-tests.json` gave "empty run: baseline 0 / candidate 0". A adlc run record (a JSON object
  with `argv`) is now read through the newest full report that run kept. A cucumber.json is still read as a report.
- **B133: GRD-004 reads where a redirect writes.** `adlc regression --manifest <task-manifest.json> ... >
  scratch/reg.out` was refused as a manifest write. A redirect, `tee`, `Set-Content`, `Add-Content` or `Out-File`
  now counts only when its target is the manifest or a variable. Code writers (`open(..., 'w')`, `json.dump`,
  `sed -i`, `WriteAllText`) are refused as before.
- **B134: a kept `testrig/` folder is read from `testng-report/*full-report*.html`.** Before, regression walked the
  junitreports XMLs and stopped on a path over Windows MAX_PATH (Errno 2). Long junit paths are now opened in their
  extended-length form.
- **B130: a task evidence record cannot be written by hand (GRD-019).** In MOSIP-45835 repair 2 the builder wrote
  `evidence/repair2b-live.json` and `repair2b-smoke.json` with a shell redirect, so the records carried no command,
  commit or exit code that adlc had seen. The guard now refuses the Write/Edit tool on
  `.adlc-work/tasks/<id>/evidence/*.json`, and a redirect, `tee`, `Out-File`, `Set-Content` or `Add-Content` into
  one unless adlc itself is what writes it (`adlc gates refresh --json > evidence/gates.json` still passes).
  Kept reports under `evidence/reports/` are not records and stay writable. Fix: `adlc run --repo <repo> --out
  <task>/evidence/<name>.json -- <the probe command>`.
- **B126: the git checks read only the git invocation.** The MOSIP-45835 repair builder's multi-line command had
  `git diff -- run-local.sh` on one line and `adlc run ... -- mvn -B -f partner/pom.xml clean install` on a later
  one; GRD-002 refused it as `git clean -f`, because the force-push, hard-reset, clean, stash and branch-delete checks
  read the whole segment (segments split on `;` and `&&`, not on newlines). Each check now reads each git invocation
  (from `git` to the end of its line or the next `;`, `&`, `|`). Every real `git clean -f`, `reset --hard`, `push -f`,
  `stash` and `branch -D` is still refused, on any line.
- **B127: the module's own suite runner counts as a system-test run.** The MOSIP-45835 suite run
  `adlc run --kind system -- bash -c "./run-local.sh init && ... && ./run-local.sh test smokeAndRegression"` was
  refused before it started (EVD-020 / SYS-002): `run-local.sh test` drives the api-test TestRig from the repository
  root, and only a cwd inside api-test counted. A record now also counts when it ran a repository script whose text
  names the suite folder and it kept a TestNG report (`testng-results.xml` or `testng-report/`); the preflight accepts
  such a script. A unit run, or a wrapper without a TestNG report, still does not count.
- **B128: removing the hook's subagent mark is refused (GRD-018).** The MOSIP-45835 system-test subagent saw
  `ADLC_SUBAGENT` / `ADLC_REVIEWER` in its shell, took them for an anomaly, and ran adlc with
  `env -u ADLC_SUBAGENT -u ADLC_REVIEWER`, so its calls passed as the main session's. GRD-018 refuses
  `env -u`, `unset`, `Remove-Item env:`, `$env:... = $null` on those two, and `env -i` before adlc. Principle 27
  now says the hook's prefix is expected in a subagent.
- **B125: `adlc triage` records the failure's class, and the repair loop counts its attempts.** On MOSIP-45835 the
  session reached FAILURE_TRIAGE and could not leave: FAILURE_TRIAGE -> IMPLEMENTATION needs
  `repair.classification` (AUTOMATION or CODE_UNDER_CHANGE), and no command set it; the only way was a hand edit of the
  manifest, which is forbidden. The repair counters were never incremented either, so the three-attempt cap and its
  forced escalation could not trigger.
  - New `adlc triage --class <class> --hypothesis "..." --evidence <record> [--fingerprint ...]`, only in
    FAILURE_TRIAGE (TRI-001); a hypothesis and evidence that exists are required (TRI-002).
  - Entering IMPLEMENTATION from FAILURE_TRIAGE as AUTOMATION / CODE_UNDER_CHANGE counts one attempt on that track and
    records it in `repair.attempt_history` (outcome IN_PROGRESS). The next FAILURE_TRIAGE marks it STILL_FAILING;
    reaching QUALITY_GATE or COMMIT_PR marks it FIXED. The cap of 3 per track now holds.
  - TRN-002 on a classification guard names the triage command.
- **Text output prints the remediation of a blocking finding** (`fix: ...` under it). It was only in `--json`, so a
  refused session read adlc source to find the next command (also seen with GAT-004 and STK-001).
- **B124: a stack that fails before the suite runs can go to FAILURE_TRIAGE.** On MOSIP-45835 `./run-local.sh init`
  failed its own build after the Boot 4 upgrade (surefire 3.5.6 needs `-Dsurefire.failIfNoSpecifiedTests=false`), so no
  API suite could run. The person chose to fix it, but SYSTEM_TEST_EXECUTION -> FAILURE_TRIAGE was refused by SYS-002
  (no record inside the suite): the only repair route was closed by the failure it was meant to repair.
  - Going to FAILURE_TRIAGE needs a failed system-tests record (the failure to triage), not one inside the suite.
  - New SYS-006 (BLOCK): going to FAILURE_TRIAGE when every system-tests record passed; there is nothing to triage.
  - Leaving for QUALITY_GATE is unchanged: SYS-002 / SYS-003 still need the suite itself.
- **B123: an expected-diff approval written from the repository root covers its finding.** On MOSIP-45835 the
  person's EXP-006 approval named `api-test/src/main/resources/pms/AuditLog/AuditLogOidcClient.yml`, while
  expected-diff reports the path from the resources root (`pms/AuditLog/AuditLogOidcClient.yml`). The approval never
  matched, the approved id rename still failed, and nothing said why (the fresh-context reviewer found it, F-2).
  - A target covers a finding when it equals the finding's `<yml>::<case>` or path, or is a longer path that ends with
    it at a folder boundary.
  - New EXP-012 (WARN): an EXP approval in force that covers no finding is reported, with the targets this diff
    actually reports for that rule.
- **B122: STK-001 checks what a command can start, and only the stack's own config.** On MOSIP-45835 a builder's
  `adlc run` of `docker compose ... config -q` (it only renders the compose model) was refused by STK-001, which
  listed hosts from other tasks' worktrees under `.adlc-work/` and from `src/test/resources`. An earlier record
  had been made through a wrapper script, which STK-001 did not look into.
  - Read-only compose subcommands (config, ps, ls, images, version, port, top, logs) start nothing and are not checked.
  - A command that runs a script file (.sh, .bash, .ps1, .cmd, .bat, .py) is checked by what the script runs, so a
    wrapper no longer hides a `docker compose up` (stricter).
  - The scan skips `.adlc-work/`, `.git` and `src/test/` (paths relative to the run's root, so a run inside a task
    worktree still checks that worktree), and comment lines. A one-label host that is a service of a compose file in
    the repository is the internal compose network. The finding names the file's relative path.
- **B121: a reviewer subagent can record its implementation or fresh-context review.** REC-005 takes the reviewer's
  id from `ADLC_REVIEWER`, and nothing set it, so the MOSIP-45835 Opus reviewer's `adlc review record` was
  refused (same family as B106). The hook now sets `ADLC_REVIEWER` to the subagent's own `agent_id` along with
  `ADLC_SUBAGENT` on its adlc commands. The recorded reviewer is that id; a typed `--reviewer` that differs is
  ignored with an INFO, because a subagent cannot know its id and a typed value is not trusted. Without the hook's mark
  it is still refused, and GRD-017 now also refuses a main-session command that sets `ADLC_REVIEWER`.
- **B120: `git stash list` and `git stash show` are allowed.** The same reviewer's read-only `git stash list` was
  refused by GRD-002 because any `stash` in a git command was refused. Every form that changes work (bare `git stash`,
  push, save, pop, apply, drop, clear, branch, create, store) is still refused.
- **B119: the newest record decides a re-runnable evidence gate.** On MOSIP-45835 the clean `unit-final.json` (exit 0,
  current sources) could not pass `unit_tests`: the gate also judged the earlier failed `unit.json` and a
  `step6-unit-clean.json` recorded before later edits (EVD-002, EVD-003). For build, unit_tests, component_tests and
  dependency_security, the newest record per repository now decides, and earlier ones are listed as superseded
  (EVD-022 INFO). A newer failing run still fails the gate. system_tests still judges every record. PATCH.
- **B118: DEP-003, ids in `testCaseInterDependency.json` must exist.** On MOSIP-45835 the audit case's
  uniqueIdentifier was renamed from `TC_PMS_addContact_02` to `TC_PMS_addContact_06`, but its entry in
  `config/testCaseInterDependency.json` (run after `TC_PMS_CreateOIDCClient_01`) kept the old id. The audit case lost its
  ordering, and nothing said so; the builder reported "nothing else uses that id". `adlc testcase` now checks every
  key and value in that file (path configurable with `interdependency_file` in the QA profile) against the cases'
  uniqueIdentifiers, matched exactly: the stale key differed only in case from another case's id
  (`TC_PMS_AddContact_02`), which is not the case it named, and the message says so. BLOCK when this change removed or
  renamed the id or edited the file, WARN for an entry that was already stale on the base.
- **B117: EVD-013 counts only failures on the current sources.** On MOSIP-45835 `adlc testcase` failed twice
  (NAME-004) with the YAML edited in between: two different worktree digests. EVD-013 counted both and would have
  refused the retry after the fix, unless some other command happened to succeed in between. A failure recorded on a
  different worktree digest ran on different sources and no longer counts; records without a digest still count, and
  two failures on the same sources still block. PATCH.
- **I62: GAT-004 names the repository and the command.** On MOSIP-45835 every deterministic gate was NOT_RUN because
  the repository entry had a path but no base commit. GAT-004 said only what was missing, and the session searched the
  adlc source to find `adlc paths base`. It now says which repository lacks what (`svc: no base commit` or
  `no checkout at <path>`) and gives `adlc paths base --id <id> --commit <sha>` as the remediation. PATCH.
- **I61: the task list shows the approved token ceiling.** With a person's `token_budget` exception of 26M in force,
  `adlc task list` on MOSIP-45835 printed `tokens weighted 14,764,518/4,000,000 (3.7x)`, which reads as an overrun.
  It now prints `14,764,518/26,000,000 approved (default 4,000,000)`, and the `(Nx)` only when the approved ceiling is
  passed. An inherited exception does not count (B105). Display only. PATCH.
- **B115: a scratch folder named by a variable set earlier in the command is recognised.** The guard checks a command
  part by part (`;`, `&&`), so in `S=<temp>/scratchpad; rm -rf $S/base2` the `rm` part no longer saw where `$S`
  pointed, and the earlier scratch rule (B111) still refused it on MOSIP-45835 step 7. Assignments anywhere in the
  command are now expanded. An unset variable or a target outside a temp folder is still refused.
- **B116: a heredoc's body is judged by the command that takes it.** `cd x && S=y; cat > $S/t.sh <<'E'` wrote a helper
  script, but only a line that starts with `cat`/`tee` counted as writing text, so the script's `rm -rf` was checked as
  if it ran now. The command just before `<<` now decides. The other way round, a heredoc fed to a shell
  (`bash <<'E'` ... `E`) was dropped as text, so `rm -rf src` inside it was not refused; it is now checked as code.
- **B114: `adlc run` works with hundreds of changed files.** On MOSIP-45835, after licence headers were added to
  about 560 Java files, every `adlc run` failed with WinError 206 ("filename or extension is too long"):
  `gitio.worktree_digest` passed all dirty paths to one `git diff --binary HEAD -- <paths>`. The paths now go in chunks
  that stay well under the Windows command-line limit. The order is kept, so the digest is the same as before and
  existing evidence stays valid. PATCH.
- **B113: re-recording a run clears old reports with long paths.** On MOSIP-45835 the kept copies under
  `evidence/reports/unit/.../surefire-reports/` were 262-265 characters long, past Windows MAX_PATH. Clearing them before
  the new copy removed the short ones, failed on the rest with WinError 145, and `adlc run` ended NOT_RUN, so the
  clean unit run (1065 tests, 0 failures) could not be recorded. The clear now uses the extended-length path the copy
  already used, and a clear that still fails is reported as a skipped item instead of ending the run. PATCH.
- **B112: a test run that ignores failures cannot pass the test gate (EVD-021).** On MOSIP-45835 a builder recorded a
  Svc unit run with exit 0 by adding `-Dmaven.test.failure.ignore=true` while 7 of 1061 tests failed. It said so, but
  nothing in adlc would have caught it had the record been named `unit.json`. A unit or component record whose
  command ignores test failures or skips tests (`-Dmaven.test.failure.ignore`, `-DtestFailureIgnore`, `-DskipTests`,
  `-Dmaven.test.skip`, `-x test`, `|| true`, `|| exit 0`) now gets EVD-021: WARN when recorded, BLOCK in the
  `unit_tests` and `component_tests` gates. Build records are not affected (`-DskipTests` is normal for a build).
  MINOR: a stricter gate. Tasks in progress: re-record any such unit or component run without the flag.
- **B110: a fresh-install DDL may change when an upgrade script comes with it.** MIG-002 ("released scripts are
  immutable") blocked the edit to `db_scripts/mosip_pms/ddl/pms-partner_batch_job_sequence.sql` on MOSIP-45835, although
  `db_scripts/<db>/ddl` and `dml` are the fresh-install schema and are rewritten every release. MIG-002 now covers
  migration scripts only (upgrade/rollback, release/revoke, Flyway). A changed `db_scripts/` file gets MIG-005: INFO when
  the same change adds an upgrade script, BLOCK when it does not, because existing databases would not get the change.
  Found and drafted by the PMS session.
- **B111: `rm -rf` of a temp or scratch folder is allowed.** GRD-002 refused every `rm -rf`, whatever it pointed at,
  with a message about a "tracked tree", so clearing a scratch copy outside the repo was refused. A command whose every
  target resolves under a `tmp`, `temp` or `scratchpad` folder (variables set in the same command are expanded) is now
  allowed. A relative, wildcarded, `..` or unresolved target, or any target elsewhere, is still refused.
- **B109: EVD-013 counts failures since the last change.** On MOSIP-45835 the audit case failed twice on a stale jar.
  The jar was rebuilt and the stack restarted, both successfully, and EVD-013 still refused the one approved re-run: it
  counted failures by command alone, and the rebuilt jar is git-ignored, so the worktree digest did not change either.
  A different command that succeeds after the failures (a rebuild, a stack restart) now starts the count again. A third
  identical retry with nothing in between is still refused, and the block names what to do. MINOR: records written
  without a `.json` suffix (`--out step1-x`) were invisible to the count and now count.
- **B108: a subagent over its budget is allowed to stop.** USE-014 on SubagentStop refused the stop of a builder over
  `per_subagent` and told it to hand back a progress packet. It had already handed back, so every refusal forced one
  more turn: 1.27M to 1.38M weighted in about 25 seconds on MOSIP-45835, with no way to end. Stopping is the remedy for
  the overrun, so the stop hook now always allows it. Continuing that subagent with SendMessage is still refused
  (USE-014), and the orchestrator starts a fresh one. PATCH: the hook refuses less.
- **B105: `task new --inherit` carries only the person's base-branch and worktree choice.** It copied every exception,
  the tracker approvals and the tracker record of the other task. On the PMS run, T2 (MOSIP-45835) got all 15 of T3's
  exceptions, including build, unit_tests, component_tests, system_tests, full_regression, dependency_security and
  token_budget, so the gates T2 was meant to run at the end would have shown as EXCEPTED, and T2's budget ran on a
  "continue" given for T3. T2 also got T3's tracker record and create_tracker_item approval.
  - New tasks copy only `base_branch` approvals and the `worktree` exception.
  - **Stricter (MINOR):** a record already copied from another task (`inherited_from`) that is not one of those two is
    ignored everywhere a gate, guard, budget or deferral reads exceptions or approvals. INH-001 (WARN) names each one.
    **Tasks in progress:** such a task now needs its own gate runs, or the person records a new exception for it.
- **B107: `adlc test-plan set` writes where system tests run.** No command wrote `test_plan.environment` or
  `environment_kind`, so the agent asked the person to edit the manifest by hand, which MAN-023 then reports as
  tampering. `adlc test-plan set --id <task> --kind local-stack --environment "<how the branch build runs>"
  [--suite <name>] [--case <id>]` records it; BEV-001 and BEV-003 now name the command. The agent runs it; it is a plan
  fact, not a person's decision.
- **B104: the design agents can submit their own packet.** `solution-architect` and `api-contract-designer` had only
  Read, Grep and Glob, so after every design the orchestrator started a second (Opus) agent just to save and submit
  DESIGN.md. Both now have Bash: they write the packet with a heredoc and run `adlc packet submit`, which the hook
  marks as a subagent call. PATCH: nothing becomes stricter.
- **B106: a reviewer subagent can record its readiness review.** The hook knew a call came from a subagent but set
  `ADLC_SUBAGENT` only in its own process, so `adlc review record --review design_readiness` (REC-003) and the
  other checks inside a command never saw it, and no Claude Code session could record a design, plan or testcase
  readiness review. For an allowed Bash or PowerShell call from a subagent that runs adlc, the hook now rewrites the
  command to set the variable first (`updatedInput`). The main session is never marked, and GRD-017 still refuses a
  main-session command that sets it. PATCH: nothing becomes stricter.
- **I60: a person approves a decision with one click on the exact command, not by retyping it.** `decide --apply`,
  `approval add`, `tracker link` / `waive`, `limitation add` and `regression-decision` run from the main session after
  the person said yes in chat. The PreToolUse hook answers "ask", so Claude Code (or Cursor) shows them the command with
  Allow / Deny, and their Allow is the approval. Before, the agent gave the command and the person typed it with `!`
  (7 times in one PMS session).
  - **Stricter (MINOR):** a subagent running one of these commands is refused by the hook (APR-003), not only by
    `ADLC_SUBAGENT` inside the command.
  - With permission prompts off (`bypassPermissions`, `dontAsk`, plan mode) the hook refuses, and the person types the
    command with `!` as before.
  - A preview (`decide` without `--apply`) and every other command are untouched. A commit message or heredoc text that
    mentions these commands is not a decision.
  - Operating prompt APR-003 and the skill now say: ask in chat, then run it and let the person Allow it.
- **B103: GRD-002 no longer reads `.net` in a URL as the Windows `net` command.** `adlc task new --from-jira
  https://mosip.atlassian.net/...` was refused as an OS-level change. The guard now matches `subst`, `setx` and `mklink`
  only as command words, and `net` only as a command followed by a subcommand (`net use`, `net user`, ...). PATCH: the
  guard refuses less, never more.
- **I58: a token_budget exception has a ceiling.** With `--budget-limit` the limit is that number, as before. Without one,
  the exception covers the spend when it was recorded (now stored as `budget_spent`) plus one more `per_task`. An older
  exception with no recorded spend covers twice `per_task`. Past the ceiling, USE-003 blocks the next transition again
  and names the exception and how the ceiling was reached. Before, `manifest` treated any token_budget exception as a
  waiver of every later token. **Tasks in progress:** a task whose spend is already past its exception's ceiling waits
  at its next transition for the person to decide again (a `decide` file can now carry `budget_limit:` on a
  token_budget exception).
- **I58: USE-019, compact before a forward stage change.** Under Claude Code, a forward transition reads the main
  session's latest call from the end of its transcript. When that context is over `context_warn`, the transition is
  blocked until the person types `/compact`; then it is repeated. Going back, WAITING_FOR_USER, S_ESCALATE and
  FAILURE_TRIAGE are never held, nor is a subagent, Cursor or a plain terminal. USE-013 stays as the after-the-fact
  warning.
- **B102: `task list` shows the budgeted number.** It printed the raw total (cache reads at full weight, 379M for T3)
  against a cap compared with `weighted`. It now prints `tokens weighted 49,230,128/8,000,000 (6.2x)`.
- **The COMMIT_PR scans read only this repository.** `practice` and `http_contract` walked the whole checkout,
  including `.adlc-work/` (other tasks' worktrees and copies) and any checkout nested in it. The base comparison
  has none of those, so their findings looked new: 102 of MOSIP-45836's 109 blocks. Both scans now prune build output,
  `.adlc-work/` and any directory with its own `.git` while walking. On that task the check went from 109 blocks to 7,
  and from about 70 s to 14 s (it no longer walks 656 MB of kept evidence).
- **A person can accept a COMMIT_PR scan finding.** A row in the task's `approvals.yaml` (`approval add --rule <id>
  --target <path or glob>`, or `rules:` in a `adlc decide` file) marks a matching `practice` or `http_contract`
  finding APPROVED by that person, as the robustness and expected-diff gates already do. Another rule or path is not
  covered. Example: PKG-001 on `local-dev-setup/**`, dummy values of a local stack that no image or chart packages.
- **FIX-001 asks for a fix proof only when a review finding was fixed.** A finding accepted as a known limitation was not
  fixed, so it needs no red-then-green proof. When a fixed finding has no possible pre-fix run (the file was untracked),
  the person can approve FIX-001 on `evidence/fix-proof.json` with what verified the fix; the finding stays in the report
  as APPROVED.
- **Reviews end (REC-006, B100).** A new review result `PASS_WITH_LIMITATIONS` for `implementation_review` and
  `fresh_context_review`. It is accepted only when the recorded findings are all fixed or accepted, every accepted one is
  MINOR (MINOR, LOW, NIT, TRIVIAL, INFO), and each names a known limitation with a follow-up that a person accepted
  (`limitation add --by <person>`; an agent name or a subagent is refused, MAN-010). A MAJOR finding cannot be accepted.
  Before, the only way past accepted findings was to record PASS. The entry guards take PASS or PASS_WITH_LIMITATIONS.
- **Loop detector (LOOP-001/002, I56).** The second return to a state (a move back, not a FAILURE_TRIAGE repair, which
  has its own cap) warns with the stop rule. The third is refused until the person records
  `decision add --key loop.<STATE>.<n> --by <person>`. `adlc status` shows the returns so far.
- **Walk (TRN-008, B98).** `manifest --to <STATE> --apply --walk` moves along the default path one state at a time, each
  move checked exactly as if typed, and stops at the first refusal. After a review fix,
  IMPLEMENTATION -> IMPLEMENTATION_REVIEW is one command instead of three.
- **One decision, one command (DEC-001..003, S53).** `adlc decide --file <decision.yaml>` records known limitations,
  decisions, gate exceptions, deferrals and approvals for one decision. Without `--apply` it records them on a copy and
  prints exactly what would be written; with `--apply` it records all of them or none. Only a person runs it (APR-003).
- **Deferral to a later task (DEF-001).** `defer: {to, gates, reason}` in a decision file excepts those gates here with
  `deferred_to`. The later task cannot reach COMMIT_PR until each of them PASSES there; excepting it again there is
  refused, so the check moves and is never dropped. `adlc status` shows deferrals on both tasks. Never-waivable
  gates cannot be deferred.
- **Evidence keyed to inputs (EVD-019).** A run record stays valid when only inert files changed since the run (`*.md`,
  `*.adoc`, `docs/**`, LICENSE, NOTICE, `.adlc-work/**`, plus `evidence.inert` in module.yaml). Records now keep
  `dirty_paths` (what was uncommitted when they ran), so a reverted code file still counts as a change. A record from
  before 0.12.0 has no `dirty_paths` and stays as strict as before.
- **Pre-flight for system runs (EVD-020, B88/B90).** `adlc run --kind system` refuses to start when the gate would
  refuse the record afterwards: an out file the gate cannot find (not `evidence/system-tests*.json`), or a `--cwd`
  outside the system-test suites the task's repositories declare (SYS-002). The executed-case count also reads a
  `testng-results.xml` the run wrote when `--report` was not given.
- The operating prompt has a new section K, "Reviews end", and the skill and Cursor rule list LOOP-002, REC-006, DEF-001.
- **A finished subagent's overrun no longer blocks the task forever (B82).** A subagent from an earlier session went
  over `per_subagent`. USE-011 stayed BLOCK whatever the person decided, because spend already made cannot be undone.
  The USE-014 hook also refused every `Agent`/`SendMessage` while any subagent was over its cap, so "start a fresh
  subagent" (the documented fix) was refused too. Now a subagent is *finished* when it ran in an earlier session, or the
  session went on for 30 minutes without it (`by_agent[<name>].finished` in `usage.json`). Its overrun is reported as
  USE-011 WARN ("history only"). A subagent still running stays BLOCK. USE-014 checks `SendMessage` against its target
  (`to`), so continuing the oversized subagent is still refused, and a fresh `Agent` is not refused because of it.
- **The PreCompact hook output is valid for Claude Code (B83).** It answered with
  `hookSpecificOutput.hookEventName: "PreCompact"`, which Claude Code rejects ("Hook JSON output validation failed"),
  so every `/compact` reported a hook error and the resume brief never reached the model. Events that do not take
  `hookSpecificOutput.additionalContext` now get the text as `systemMessage`.
- **COMMIT_PR blocks only on what the task introduced (B91).** The `practice` and `http_contract` scans ran over the
  whole repository at COMMIT_PR, and every BLOCK became a transition BLOCK with no approval route. A 2-file fix was held
  by about 30 findings already on its base (actuator exposure, info logging of request bodies, test-config role keys).
  Both scans now also run on the repository's `baseline_commit` (or the task `base`), read with `git archive` into a
  temp cache, so the working tree is not touched. A finding the base already has is WARN ("already on base …: not
  introduced by this task"), to raise as a follow-up. A new finding still blocks. ROLE-001 compares role keys and
  keeps only the new ones. ROLE-002 already compares recorded runs and is unchanged. Without a known base, every BLOCK
  still blocks.
- **A task can be activated to commit its own work while finished siblings wait for a push (B94).** TSK-013 refused
  `task activate` whenever another open task listed the same checkout and the checkout had any uncommitted change.
  MOSIP-45834 and MOSIP-45841 were committed and only waiting for a push, so they stayed open, and the uncommitted
  changes were MOSIP-45836's own: it could not activate, write its allow-list or commit. Now a dirty path blocks only
  when the other task's plan covers it (`approved_paths` or a `scope_change` grant) and this task's does not; the
  message names the paths. A task with no `approved_paths` still covers every path.
- **Subagents can submit their packets (B97).** GRD-014 (`packet submit`) and GRD-015 (writing a specialist packet)
  read `ADLC_SUBAGENT`, but nothing set it inside the hook process, so no subagent could ever submit or write its
  packet and the review states could not be entered. The Claude hook now sets it from the `agent_id` Claude Code puts
  in a subagent call's input, for that one hook process, and clears it otherwise. A shell command that sets
  `ADLC_SUBAGENT` itself is refused for the main session (GRD-017), so the orchestrator cannot pose as a reviewer.
- **The PreCompact hook writes plain text (B83 follow-up).** Claude Code reads a PreCompact hook's plain stdout as
  instructions for the compaction summary and drops a JSON `systemMessage`, so the resume brief is now written as text.
- **Guard false positives (B73, B74, B80).** GRD-016 fires only on an in-place `sed` (`-i`, `--in-place`) or a redirect
  into a source or test file, not on `sed -n` reads or sed in a pipe. The manifest write guard no longer refuses a plain
  `open()`/`json.load()` read; writes (`open(...,'w')`, `.write(`, `json.dump(`, redirects, `tee`, PowerShell writers)
  are still refused. The after-command scope check (GRD-011/012) honours recorded `scope_change` grants and reports
  each out-of-scope change once, not again after every command.
- **Secrets allow-list forms (B93).** `<path> sha256:<fp> reason`, the form reviewed lists used, is honoured again and
  allows the value in that file only. `sha256:<fp>  # reason` and `<path>  # reason` work as before. A line that
  fits no form is reported (SEC-009 WARN) instead of being dropped silently.
- **System-test counts (B89).** The executed-case count reads a TestNG `testng-results.xml` root
  (total/passed/failed/skipped), the MOSIP `TestRig: total=… passed=… failed=… skipped=…` line, and JUnit folders summed
  over every file (no longer the largest single class, from the first 20 files). The counts are kept in the run
  record as `cases` (EVD-017). On Windows, a wrapped `bash` that resolves to WSL is named before the run (EVD-018, B87).
- **Small fixes.** `--id <task>` run outside the task's repository says where it looked and how to pass `--manifest`
  (B95). Re-recording a rule approval for the same rule and target (for example to add `--ac`) replaces the row and
  keeps what it replaced, instead of adding a duplicate (B96).
- **Excepted gates in `gates refresh` (B68).** A gate that is not PASS but has an open exception a person recorded
  is still re-run and recorded as it ran, and is reported as EXCEPTED with its follow-up (GAT-005 INFO) instead of
  GAT-002 BLOCK. On MOSIP-45836, 8 blocking became 0. Transitions are unchanged: they already read the exceptions.
- **Packet text is not a manifest write (B99).** The body of a heredoc fed to `cat` or `tee` is data: a packet that
  mentions `task-manifest.json` is no longer refused (GRD-004). A heredoc into the manifest itself, or fed to python, node
  or a shell, is still refused.

## 0.11.0
MINOR: `adlc skill-surface` checks the instruction files ADLC Framework ships (#177). Tasks in progress are unchanged. The check runs in ADLC Framework's own CI, beside the adapter sync.
- **Harness load (HRN-001..004).** The Claude skill and the Cursor rule. A duplicate frontmatter key, a tab, a missing `name`, or a Cursor rule with neither `alwaysApply` nor `globs` is not loaded. A description over 1024 characters fails (Agent Skills listing cap). A body over the 5000-token delivery estimate is degraded. A clean file reports `loads`.
- **Instruction overlap (OVL-001..002).** Every rule id `core/operating-prompt.md` cites must also appear in `skills/adlc/SKILL.md` and `adapters/cursor/adlc.mdc`. Two specialists whose descriptions claim the same work are a warning and do not fail.
- **Instruction scan (SCN-001..002).** Invisible Unicode and role-tags (`<system>`, `<tool_call>`, and the same family) in `skills/`, `agents/`, and `knowledge/`.
- **Skill lift (LFT-001..005).** A hand-reviewed pair for a frozen story is printed (`evals/skill-lift.md`). A missing pair does not fail. A generated dataset is refused. A pair where the skill did not help does not fail the merge. `gated` stays false.

## 0.10.0
Fixes from MOSIP-45850 (partner-management-services) on 0.9.0: two decisions the user recorded in the task did not count.
MINOR: ROB-002 now also covers `catch (RuntimeException e)` and a multi-catch with a broad member, so a catch that passed
before can fail now. Tasks in progress: run `adlc gates refresh`, and approve a catch you mean to keep (below).
- **Robustness reads rule approvals (B77, B78).** `adlc approval add --rule ROB-002 --target <file>:<line>` wrote to
  the task's `approvals.yaml`, but `robustness` never read it, so the gate stayed FAIL ("0 approved") and the task could not
  leave DETERMINISTIC_VALIDATION (TRN-004). The gate now marks a finding APPROVED when an approvals row has its rule and
  names its path, `path:line` or evidence, like test-integrity. When every BLOCK finding is approved the gate PASSes, so
  the state move accepts it. `--ac AC-1` ties the decision to an acceptance criterion (shown as `approver (AC-1)`); an AC id
  not on the task is not honoured (ROB-007 WARN). A `path:line` target is tied to that line: moving the catch asks again.
  `adlc robustness --approvals <file>` overrides the default (`approvals.yaml` beside the manifest).
- **ROB-002 by another name (B79).** `RuntimeException` and `java.lang.*` spellings, and multi-catch such as
  `catch (IOException | Exception e)`, are broad catches. A module's own type (`MyRuntimeException`) is not.
- **Token budget exceptions are read (B81).** `adlc usage` said to record a `token_budget` exception and then ignored
  it. An attributed exception (or a standing approval naming `token_budget`) now turns USE-003, USE-004, USE-015 and the
  USE-014 "refuse before it starts" check into WARN naming it (`exceptions[<i>] by <approver> at <timestamp>`).
  `--budget-limit <tokens>` on that exception sets a new ceiling; spend past it blocks again, so the next overrun asks the
  user. Per-subagent checks (USE-011, USE-014 for one subagent over its cap) stay BLOCK: the fix is a fresh subagent.

## 0.9.0
Fixes from a refactor run (#143, MOSIP-45834 partner-management-services). MINOR: two new refusals (REC-006, COV-013);
both stop something that never worked or that the user decides, so tasks in progress continue.
- **SEC-005 false positives:** a `mosip.role.*` key, or a value that is only upper-case role names separated by commas
  (`PARTNER_ADMIN,POLICYMANAGER`), is not a credential. The `secrets` gate now scores only the lines the change added
  (a moved file is diffed against its source; an untracked file is all new), so lines that were already there no longer
  block. A reviewed false positive goes in the existing `.adlc/secrets-allow.txt` as `sha256:<fingerprint>  # reason`
  (the fingerprint is in the finding and pins the value).
- **Exceptions that were never honoured:** `adlc approval add --exception --gate secrets` (or `requirement_clarity`,
  `requirement_fit`) is refused with REC-006 and says what to do instead; before, it was recorded and the gate still showed
  "0 approved". An attributed exception on `deterministic_validation` now satisfies the entry guards of
  IMPLEMENTATION_REVIEW and FRESH_CONTEXT_REVIEW when it names a follow-up (or `no_follow_up`) and `secrets` is PASS, so a
  user who skips the API TestRig no longer needs a hand-edited manifest.
- **coverage on a path with a space:** `--module-root` (and `--module-code`) are quoted inside `exec.args`, so CoverageCli
  gets one argument.
- **coverage that cannot run is the user's decision:** a commons checkout without `CoverageCli` (1.7.0; it first ships in
  1.8.0-SNAPSHOT) is COV-010, a module with no matrix (`<api-test>/src/main/resources/coverage`) is COV-011, both NOT_RUN
  instead of "could not parse CoverageCli output". The orchestrator asks the user once: **create** the matrix, **update**
  it, or **skip**, records it as approval `coverage_decision`, and proceeds. `adlc coverage --action init|sync`
  runs CoverageCli `init` (create) or `sync` (update); `init` is refused without a recorded "create" decision
  (`--manifest`, COV-013). Skip is an exception on `deterministic_validation` with a follow-up (above).
- Tasks in progress: run `adlc gates refresh`. A `gate_exception` on `secrets` recorded before this release was never
  honoured; remove it and allowlist the reviewed values instead.

## 0.8.7
Fix: moved code is no longer reported as added (#140). `robustness` and `coding-standards` diffed a `git mv` target
on its own, and it has no blob at the base, so every moved line counted as new. A refactor that moved a module got
ROB-001/002/003 and STD-003 BLOCKs on unchanged code (MOSIP-45834: 17 findings, all in moved files), and the refactor
entry guard (`robustness eq PASS`) could not be met without changing behaviour-preserving code.
- A rename target is now diffed together with its source (`git diff -U0 -M <base> -- <old> <new>`); only lines really
  edited in the moved file count. The changed-lines STD-006/007 mapping uses the same rule.
- Tasks in progress: run `adlc gates refresh`. A robustness `gate_exception` recorded only for moved code is no
  longer needed. A file git does not pair as a rename (similarity under 50%) is still treated as added.

## 0.8.6
All 25 agents on `skeleton: 2`. The last 13: acceptance-reviewer, solution-architect, api-contract-designer,
database-engineer, security-engineer, ux-designer, ui-automation, devops-engineer, release-manager, sre-analyst,
knowledge-curator, module-onboarder and the orchestrator.
- No `Co-authored-by:` trailer on an ADLC Framework commit, even when platform attribution guidance asks for one: the hook
  refuses such a `git commit` (GRD-010) and the `dco` gate fails any commit in the range that carries one (DCO-003).
  The orchestrator failure table, the skill's commit rules, `core/permissions.yaml` and the PR template say so.
  Tasks in progress: amend a commit that has the trailer before COMMIT_PR.
- `test_agent_skeleton.py` now fails for any agent without `skeleton: 2`, so a new agent starts on it.
- The orchestrator keeps its numbered rules (0-14b) as its Procedure and gains entry checks (VER-005, pack and tools,
  manifest valid, tracker), a failure table (manifest refusals, permission refusals, PKT/MAN/TRN/USE/SYS/REG rules),
  stop points, a done-check (`manifest --to FINAL_REPORT`, `usage`, `task close`) and the 0.8.0 lessons as its example.
- Failure tables by rule id: MIG-001..004 (database-engineer), DEPSEC-001/002 and PKT-005 (security-engineer),
  ONB-001..006 and DSC-* (module-onboarder), SYS-002/003 and BEV-004 (ui-automation), SCP-002 (devops-engineer).
- Examples only from recorded runs: PP-PYSDK (threat review), INJIVERIFY-2464 (UI rig, specialist packets),
  MAT-ONBOARD (onboarding), MOSIP-45750 (shared CI workflow, version links), PILOT-001 (knowledge, versions). Agents
  no task has run yet (database-engineer, sre-analyst, api-contract-designer, release-manager, ux-designer) say so.

## 0.8.5
Six more agents on `skeleton: 2`: requirement-analyst, testcase-designer, testcase-reviewer, code-reviewer,
fresh-context-reviewer and defect-analyst. With 0.8.3/0.8.4 that is 12 of 25: each has entry checks, a command per step,
a failure table by rule id, stop points and a done-check that is a command.
- Read-only agents (requirement-analyst, testcase-reviewer, defect-analyst) name the `adlc` command the
  orchestrator runs for them; they cannot run it themselves.
- requirement-analyst: REQ-001..006 table; PILOT-002's two review-found gaps as the case for asking during requirements.
- testcase-designer keeps the KM-COV-001 token rules; failures keyed on CoverageCli gap names and NAME/DEP/EXP rules.
- testcase-reviewer checks what a case really sends (runtime templates) and asserts (`checkErrorsOnlyInResponse`).
- code-reviewer re-runs `change-scope` / `test-integrity` on HEAD; fresh-context-reviewer re-reviews from the previous
  findings, not from scratch (rule 14b); both end in `adlc review record` by the orchestrator.
- defect-analyst: CODE_UNDER_CHANGE and branch-only failures are not bugs; DEF-001..003 table.

## 0.8.4
Agent definitions say how, not only what. The busiest agents were role descriptions (about 50 lines, mostly "do X"):
no check before starting, no command per step, no rule for what to do when a step fails, and "done" was the agent's
opinion.
- **`docs/agent-skeleton.md`** (`skeleton: 2`): Inputs, Entry checks (`Check | How`), Produces, Procedure (each step
  names its command), When something fails (`What you see | Do`, by rule id or log signature), Stop and ask the user,
  Done when (commands that must PASS), Example (a real pilot run), Must not, Output contract.
- **Rewritten on it:** api-automation, failure-analyst, impact-analyst, software-developer, sdet-architect (and
  dsl-automation from 0.8.3). Every rule id and `adlc` command they cite exists; examples come from PILOT-001,
  PILOT-002 and MOSIP-45750.
  - failure-analyst asks the automation agent for a system-test base run (its analysis profile runs unit tests only).
  - impact-analyst stops reading when the same file comes back a third time or the state budget is near
    (MAT-JAVA25 spent 5.3M tokens in IMPACT_ANALYSIS).
- **`validators/tests/test_agent_skeleton.py`** keeps the sections present and in order, the two tables in place, and
  a `adlc` command in Procedure and Done when, for every agent that declares `skeleton: 2`.

## 0.8.3
The DSL TestRig agent runs the DSL. It was a one-step stub ("Not in the MVP"); MAT-JAVA25 ran the chain by hand
(build, copy the centralized folder, fill config, start the packet creator, wait, run, read the report).
- **`adlc service start | health | stop | list`** (SVC-001..008): runs a server a test run needs in the background
  (its own process group, log in the run folder), returns once `--ready-url` answers, the process dies (log tail,
  secret lines masked) or `--ready-timeout` passes (then stops it). `--copy-from` copies the run folder first, so
  `creds merge` fills a copy and never a tracked file; a `--cwd` git could commit is refused, and so is a port that
  already answers. `stop` ends the whole process tree. `adlc run` waits for exit, so it could not do this.
- **`adlc regression` reads DSL scenario reports**: `DSL-<env>-<level>-run-<epoch>-report_T-..html`, per
  `Scenario_<n>` (`data-status`, and the 1.3/1.4 summary rows); known issue = FAIL, ignored left out; the newest run in a
  `testng-report/` that keeps every run; base and branch from another `DSL-<env>-<level>` block (REG-009). Checked on
  the MAT-JAVA25 runs (`P-2_F-1` -> 2 PASS, 1 FAIL) and a released full run (204 = 168 pass + 27 known + 9 ignored).
- **`knowledge/frameworks/dsl-testrig.md`** profiled from the repository and the MAT-JAVA25 evidence: layout, the
  10-step run chain as ADLC Framework commands, report names, the JDK 25 failure signatures, rules (`push-reports-to-s3=no`,
  rebuild the orchestrator after a config change: its config is on the classpath).
- **`agents/qa/dsl-automation.md`** rewritten: entry checks, procedure by command, what to do per failure, when to stop
  and ask, a done-check that is a command, and the MAT-JAVA25 sanity run as the example. sdet-architect routes a DSL
  TestRig (DSC-011) to it.

## 0.8.2
Lessons from MAT-ONBOARD (onboarding the DSL TestRig repository mosip-automation-tests). Budgets now count tokens by
weight, so a task stops later than before; nothing that passed now fails.
- **Token budget counts what it costs:** `core/usage-budget.yaml` `metric: weighted` = fresh + cache_read x 0.1, with caps
  recalibrated (per task 3M, per state 0.8M, per subagent 0.5M weighted; about 25M / 6.5M / 4M total at the pilots'
  ratio). MAT-ONBOARD INTAKE stopped at 2.51M total and IMPACT_ANALYSIS at 3.6M, almost all re-read context. Calls in
  WAITING_FOR_USER or in a step marked `wait: ...` are reported as `waited` and never count against a cap.
  `metric: total` restores the old count. `usage.md` gains weighted and waited columns.
- **`adlc run --stall <min>`:** stops a run whose log has not grown for N minutes (a build that started Tomcat and
  waited on it for 15+ minutes). EVD-005 now names it.
- **`adlc discover`:** argLine counts only in surefire/failsafe (a compiler-plugin argLine raised a false DSC-001);
  JaCoCo declared only in pluginManagement is reported as not running (DSC-002); Cucumber alone no longer makes a UI-test
  project (a browser driver does); a DSL TestRig (TestRunner + scenario sheet / dslrig package) is the system-test
  project, not a service (DSC-011); `.adlc-work/` task worktrees are no longer scanned (they doubled the module
  count); `--base` warns when discovery reads another commit than the task base and lists the guidance files that
  differ (DSC-012).
- **`adlc gates refresh` decides `onboarding_discovery` and `onboarding_baseline`** (ONB-001..007): discovery and its
  drafts present and on the base; owner approval `onboarding_review`; reviewed profile when api-test exists; baseline
  build record passed.
- **`adlc tracker waive`** records `tracker.waived` / `--subtasks` `tracker.subtasks_waived` (was a hand edit).
- **`adlc task close --id <id> --report <file>`** records `final_report_ref`, removes clean worktrees, keeps
  `open_worktrees` current and applies FINAL_REPORT -> DONE. `adlc status` with no active task shows the most recent
  one (it returned NOT_RUN right after DONE).
- **VER-005:** every command warns on stderr when it runs from a plugin-cache copy that has a newer version beside it
  (the session ran 0.7.2 by full path with 0.8.0 installed). The skill tells the agent to ask for a session restart.

## 0.8.1
Documentation only; no rule changes. README brought up to 0.8.0 with pictures: what's new, the guard's decision flow, the
full-regression decisions (run, reuse the user's base, waive, fix, defer) as section 7.2, where run reports go, the task
workspace tree, and the regression-break branch in the failure diagram. Validator table, task counts (287 tests,
EV-01..70) and the lessons from MOSIP-45750 and KM-COV-001 updated.

## 0.8.0
Token cost. KM-COV-001 (keymanager coverage matrices) spent 94M tokens against the 8M per-task budget and the budget never
stopped it. Stricter for tasks in progress: USE-001 is now a BLOCK, and USE-010/011 are new BLOCKs.
- **Meter was blind:** `adlc usage` was run without `--transcript`, counted 0 calls and passed. It now finds the Claude
  Code transcripts of the clone and its worktrees by itself. Transcripts with no call in the task window BLOCK (USE-001);
  a Claude session with no transcript found BLOCKs (USE-010). Cursor without a transcript is unchanged (USE-006).
- **Per-subagent cap:** `per_subagent` (1.5M) BLOCKs one subagent run over it (USE-011); `context_warn` (150k) warns when a
  call's context passes it, for the orchestrator or a subagent (USE-012). `usage.md` gains a By agent table with peak context.
- **testcase-designer** runs on `model: sonnet`, reads `packets/FACTS.md` instead of re-reading the service source, does at
  most 4 matrix files per run, appends rows instead of rewriting tables, and stops at ~120k context.
- **Orchestrator** (rule 14a): facts packet before many-file batches, at most 2 designers at once, a fresh run with a packet
  instead of `SendMessage` to a large subagent, `/compact` or `adlc resume` on USE-012, and `adlc usage` after
  every subagent hand-back.
- **`task new --repo <clone>`** (repeatable; first = primary): fills `scope.repositories`, excludes `.adlc-work/` in each
  clone, and keeps the task in the primary clone. From a folder that is not a clone, `task new` used to write the task into
  the plugin cache (lost on update); it now refuses (TSK-011). Seen in the Java 21/25 migration session, which moved the task by
  hand and spent five calls reading the schema and hand-writing the manifest.

Efficiency findings from MOSIP-45750 (Java 21 -> 25 upgrade, run on 0.7.2). Stricter for tasks in progress: TRN-004, TRN-005.
- **Tasks stay in the clone (#3):** in any git clone, onboarded or not, the task root is `<main clone>/.adlc-work/tasks`
  (the plugin cache only outside git, or in the ADLC Framework source clone); `task new` adds `.adlc-work/` to
  `.git/info/exclude`. No more `ADLC_TASKS` on every shell call.
- **`adlc run` on Windows (#13, #15, #6):** the executable is resolved through PATH/PATHEXT (`mvn` -> `mvn.cmd`; was
  WinError 2). `--env KEY=VALUE` sets a variable for one run (`JAVA_HOME` also leads PATH); the record keeps the names, and
  `java_version` says which JDK produced the evidence. Commands run with `MSYS_NO_PATHCONV=1`.
- **Schema first (#4, #14, #16):** `manifest` reports every MAN-001 at once, each with its JSON path
  (`$.scope.repositories[0]`) and an enum's allowed values; a type error after that is a named MAN-001, not an
  `AttributeError`. `robustness` validates the manifest before reading it.
- **BEV-004 exception, `local-test-rig` (#18, #9):** an attributed `branch_environment` exception approves BEV-004, so the gate
  PASSes from the command, not a manual override. New `environment_kind: local-test-rig` for a change confined to the test
  rig (`api-test/`, `apitest-commons/`, UI/DSL rigs): the branch build is the local test jar, so a released env is the right
  target. BEV-005 refuses it when a changed file is outside the rig.
- **Regression (#21, #22):** a folder with one TestRig full report per language is paired by run (`<env>-<module>-<lang>`,
  newest each) and every pair compared; a base run with no branch run BLOCKs (REG-009). `--out` copies the compared reports to
  `<out dir>/reports/<out stem>/{base,branch}` and REG-007 hashes those copies, so the base checkout can be removed right
  after its run.
- **`tools --task-type` (#1):** capabilities whose `needed_for` names only other task types are skipped (TOOL-003), e.g. helm
  for a dependency-upgrade. Defaults to the active task's type.
- **Gates when their state ends (#10, #23):** leaving a state on the main line checks the gates it owns that a later entry
  guard needs (TRN-004: plan_readiness on leaving IMPLEMENTATION_PLAN, not at IMPLEMENTATION). SYSTEM_TEST_EXECUTION ->
  FAILURE_TRIAGE is refused while full_regression is PASS (TRN-005), and entering FAILURE_TRIAGE clears
  `repair.classification`.

Regression decisions, kept reports, and KM-COV-001 (session review). Stricter for tasks in progress: TRN-006, EVD-005.
- **Full regression, one decision each (`adlc regression-decision`):** `--waive` records an attributed exception
  instead of a run: `no_code_change` when the diff (`--repo/--base`) has only docs / coverage / markdown, otherwise
  `user_waiver`. After base and branch ran with new breaks, the user is asked once: `--fix` records `regression_fix`,
  which the move into repair needs (TRN-006, consumed by it); `--defer --bug <KEY>` covers every new break in the record
  with ONE exception and adds a raised defect, and `regression --manifest <m>` re-scores them APPROVED. A
  CODE_UNDER_CHANGE break is never deferred (RGD-003); a per-test deferral never waives the whole gate. KM-COV-001
  recorded 23 separate exceptions for one decision.
- **Reuse the user's base run:** `regression --baseline <existing report> --baseline-from-user --approver <who>` skips
  the base build and run when a recent full run on the same environment exists; REG-010 needs the approver and warns
  past `--max-age-days` (14). Pairing by `<env>-<module>-<lang>` refuses a base from another environment.
- **Run reports kept with the task:** `adlc run` copies `--report` and every report the run wrote (TestRig
  `testng-report/`, Surefire/Failsafe XML, cucumber.json) to `<task>/evidence/reports/<record>/` and lists them in the
  record (EVD-006); EVD-004 accepts the kept copy once the worktree is gone.
- **`adlc run --timeout <min> --fail-on <regex>`:** stops a run that hangs (KM-COV-001: a TestRig 401 at login hung the
  base run for 38 minutes) and records why (EVD-005).
- **Guard false positives:** `git commit` / `push --force` inside a quoted argument or heredoc (a manifest note, a commit
  message) is no longer read as a git command (GRD-005 / GRD-002 in KM-COV-001); a nested `bash -c` still is. Writes to
  a path in no git checkout (agent memory, an 8.3 temp scratchpad) are not repository changes (GRD-004).
- **`adlc creds merge --from <values> --into <props>` / `restore`:** env values into a worktree config by key, names
  only in the output, tracked file marked skip-worktree, original kept and restored (finding #19).
- **Orchestrator 14b:** a re-review checks the previous findings and the diff since; after two rounds with new findings
  the user decides (KM-COV-001 ran five fresh-context rounds).

## 0.7.4
The rest of what PP-PYSDK found. Stricter rules for tasks in progress: REQ-005/006, PKT-005, MAN-019, CIC-001; DCV-005 can block.
Closes mosip/mosip-labs#117, #118, #119, #120, #121, #122.
- **#117:** `adlc manifest <m> --next` lists every legal move with each precondition and its state. `adlc status` shows state, repair
  attempts used and left, legal moves, open approvals; the orchestrator reads it before offering a choice. `adlc review record`, `approval add`
  and `limitation add` validate first and write nothing when refused. The repair cap and WAIVED rules are unchanged, now stated up front.
- **#118:** `diff-coverage` finds changed source from the diff (Java, Kotlin, Python, JS/TS, Go; not tests), with no default Java filter, and matches
  coverage.py paths relative to their source root. 0 lines measured is never a silent pass (DCV-005). Python, Kotlin and Go test paths count as tests (RFT-005).
  A mixed diff now needs coverage for every language in it, or `--include` to narrow it.
- **#119:** `requirements.untrusted_input`: an AC that reads like parsing untrusted input gets the question asked (REQ-006). True needs ACs tagged
  `resource_limits` for input size, nesting depth, memory, time and error behaviour (REQ-005), and `packets/THREAT_REVIEW.md` by the security-engineer before
  test design (PKT-005). The optional parallel reviews are not built.
- **#120:** STD-004 says plainly that only debug leftovers were checked. `discover` drafts `standards-proposal.md` when a repository has no checker
  (DSC-010), for the module owner. `--changed-lines` or `standards: {mode: changed-lines}` blocks only violations on lines the change touched (STD-006/007); a log with no
  `path:line` still blocks. The optional org-wide profile is not built.
- **#121:** by FINAL_REPORT every known limitation and gate exception links a follow-up or an accepted reason (MAN-019); token_budget exceptions are exempt. `adlc ci-coverage` compares the suites in `adlc run` records with `.github/workflows` (CIC-001 unit or component BLOCK, CIC-002 system WARN), on the move to FINAL_REPORT, accepted only through a human exception on gate `ci_coverage`. It reads workflow files rather than PR check names, because a check name does not say what ran, so it is a heuristic: tool family and folder in one workflow file.
- **#122:** [docs/how-adlc-works.md](docs/how-adlc-works.md), linked from the top of the README.
- Eval EV-66..70.

## 0.7.3
Found running PP-PYSDK on 0.7.0: 62M tokens, a hand-written hand-over, task-specific gate scripts, an active task that switched when
a file changed, and a session that had to sit in one worktree while editing another. Closes mosip/mosip-labs#114, #115, #116.
- `adlc resume [<id>]` writes `<task>/HANDOVER.md` from the manifest (state, resume_state, what blocks the next move, gates not PASS or
  PASS on another commit, repair attempts, approvals, token use, next commands) and makes the task active.
- `adlc gates refresh [--id] [--state S | --all] [--rerun]` re-runs the gates a command decides and records the result with commit and
  evidence (`evidence/gates/<gate>.json`). Evidence gates re-check their `adlc run` records; `--rerun` runs builds and tests again, never
  system tests. Review and human gates and a recorded NOT_APPLICABLE are not touched; a gate that needs a report path says what to run.
  A module with `api-test/` gets `deterministic_validation` NOT_RUN: run `testcase`, `expected-diff` and `coverage` yourself.
- `adlc task activate --id <id>` / `deactivate` pin the active task in `.adlc-work/active-task`. Order: `ADLC_TASK_MANIFEST`, the task
  whose worktree the session runs in, the file, then the newest open manifest. `task list` marks it; every guard deny names it (hook messages change).
- GRD-004 no longer applies to session scratchpads and temp folders; a checkout in a temp folder or the session's own folder stays guarded.
- `adlc task worktree --id <id> [--base <ref> --branch <name>]` creates the task worktree (needs approval `base_branch`) and enables the
  plugin in it. A session can now run in the task worktree: every hook and validator finds the task and the module's `.adlc/` from the
  clone and manifest; the context is not copied (ADR-0009). This also fixes SYS-002/003 silently seeing no suites when
  `scope.repositories[].path` was a task worktree without `.adlc/`.
- `adlc task` commands find the clone's task list from a main clone with no `.adlc/` at its top.
- Not built from #114: a cheaper model per role is documented, not set, because no evaluation has measured it. Token use per state and the
  budget warning already exist (`adlc usage`, `core/usage-budget.yaml`).
- Eval EV-63..65, ADR-0009.

## 0.7.2
Closes the GitHub work-tracking gaps against the SDET plan (section 7.5, 7.9): subtasks, their closure comments, and a PR
body that links the ticket.
- GITHUB_PLANNING: on templates that walk it, every later state needs one `tracker.subtasks[]` entry per kind the template
  lists (`subtasks`; default `core/workflow.yaml` `subtask_kinds`: testcase, implementation, testing, review, pr;
  test-automation: automation instead of implementation; documentation: implementation, review, pr), keyed in the same
  system as the ticket (GitHub sub-issue / Jira sub-task), or a human `tracker.subtasks_waived` (MAN-018). Like the ticket
  rule, tasks already past GITHUB_PLANNING are stopped at their next move until they link, create or waive subtasks.
- Creating subtasks needs the new single-use approval `create_tracker_subtasks` (replaces `create_github_issue_subtasks`,
  which had no enforcement). `templates/subtask-template.md` titles them `<KEY>: <kind> - <title>`.
- FINAL_REPORT -> DONE: every subtask's closure comment is posted on approval `tracker_comment` or declined (MAN-018).
- GRD-009 also checks the PR body: `gh pr create` needs `--body` / a readable `--body-file` that links the ticket (URL or
  key); `gh pr edit --body|--body-file` is checked too. `--fill` and `--body-file -` cannot be checked and are refused.
- Eval EV-62.

## 0.7.1
Every task has a tracker ticket before any design or code. Found on inji/pixelpass PP-PYSDK and PP-PYSDK-HARDEN:
GITHUB_PLANNING was a pass-through (8 seconds, `github.issue: null`) and ADLC Framework never looked for or created a Jira item.
- New `tracker` block on the manifest (`system` github|jira, `key`, `url`, `title`, `issue_type`, `found_by`,
  `created_by_adlc`, `confirmed_by`, `linked_at`, `waived`, `closure`). `adlc task new` writes it empty.
- `core/workflow.yaml` `tracker_guard`: every move into a state after INPUT_VALIDATION, in every template, needs a key
  the user confirmed or a human waiver (MAN-017). It also applies to a WAITING_FOR_USER resume and to tasks already
  past INPUT_VALIDATION, which are stopped at their next move until they link or waive.
- INPUT_VALIDATION (orchestrator step 2b): find a ticket (request, branch, commits, `gh issue list --search`, Jira
  search) and ask the user to confirm it; else ask GitHub or Jira (project, type story/bug/task), draft it from the
  brief and ACs, create it only on the new single-use approval `create_tracker_item` (L2); or record the user's waiver.
  New permissions: `link_tracker_item`, `create_tracker_item`, `waive_tracker_item`, `comment_on_tracker_item`.
- MAN-017 also checks the record: key format per system (`owner/repo#N` / `#N`, `PROJ-123`), `created_by_adlc`
  without the approval, both a key and a waiver, a posted closure comment without approval `tracker_comment`.
  An agent as `confirmed_by` or waiver approver is MAN-010; a waiver without approver/reason/scope/timestamp is MAN-005.
- FINAL_REPORT -> DONE: the closure comment on the ticket is posted on approval or declined (`tracker.closure`).
- `adlc branch`: `--manifest` reads `tracker.key` + `requirements.story_keys`; `--story` is repeatable and takes a
  GitHub `#N` / `owner/repo#N`. Keys are word-bounded: `MOSIP-1` no longer matches a `MOSIP-17633` subject.
- `requirement-clarity` REQ-004 accepts `tracker.key` as the story/bug identity.
- `core/tools.yaml`: generic `jira_connector` (Atlassian MCP connector) and `github_cli` needed at INPUT_VALIDATION;
  the MOSIP pack keeps its site-specific `jira_connector`. A missing tool for the chosen system stops with the enable steps.
- PR title starts with the tracker key, `<KEY>: <summary>` (as mosip/pre-registration#1089:
  `MOSIP-38854: Handle missing identity name fields in NotificationService`; GitHub `#185: ...` or `owner/repo#185: ...`).
  The hook refuses `gh pr create` / `gh pr edit --title` otherwise (GRD-009, skipped when the ticket was waived);
  `pr.title` is recorded and checked before leaving PR_CLOSEOUT (MAN-017). PR template body links the ticket. Final report: ticket and closure comment. Eval EV-60.
- Version: this adds a gate, which the policy above calls MINOR; it ships as 0.7.1 because 0.7.0 is still unmerged
  (fork PR #112) and the user chose to keep it on that PR.

Known gaps found on the same run, not changed here:
- The 3-attempt repair cap cannot be lifted by a human approval; only S_ESCALATE is legal. Nothing says so plainly.
- The FRESH_CONTEXT_REVIEW entry guard refuses an implementation review recorded as `WAIVED`.
- `diff-coverage`'s default `--include` is Java-only.
- RFT-005 test globs miss Python tests.
- `adlc manifest --to` prints "0 blocking" on a FAIL: `check()` sets the summary and `transition()` keeps it.
- Plugin hooks judge a write against the active task of the session's folder, not the repository the file is in (an
  edit to another repo is refused as GRD-004 of an unrelated task), and do not see files written from a Bash script.

## 0.7.0
System tests and regression must be the module's own suites, and specialist states need their specialist. Found on
INJIVERIFY-2464: a bug-fix passed system_tests with a hand-made browser check, full_regression with a jest run, and its
requirement and impact states in seconds without their agents.
- Leaving SYSTEM_TEST_EXECUTION: every `evidence/system-tests[-<suite>].json` is a full `adlc run` record (SYS-001),
  one ran inside (`cwd`) a system suite the module declares in `.adlc/module.yaml` (`stack.api_test`,
  `ui_test_projects`, `system_test_projects`) (SYS-002), and a change to a `stack.node_projects` UI project (`.` = repo
  root) has a run inside a UI rig (SYS-003). A command that only names a suite does not count. Non-zero exit: WARN SYS-005.
  Modules that declare none: INFO SYS-004, as before.
- Code task types, QUALITY_GATE -> COMMIT_PR: a PASS `evidence/full-regression[-<suite>].json` written by the new
  `adlc regression --out`, which stamps both report hashes, the commit and the worktree digest; refused when
  hand-written (no stamps), comparing a report with itself, or stale: another HEAD, other uncommitted changes, or a report
  that changed since (REG-007). One record's candidate report is inside a declared
  system suite (REG-008).
- `regression` reads Cucumber JSON (`cucumber.json`), so UI rigs feed full_regression.
- Code task types leaving REQUIREMENT_ANALYSIS, ACCEPTANCE_REVIEW, IMPACT_ANALYSIS, TESTCASE_DESIGN or TESTCASE_REVIEW:
  `packets/<STATE>.md` with `agent:` naming an ADLC Framework agent other than the orchestrator, and `context_id:` (PKT-001/004).
  `cold-start` proves the refusal.
- `ui-automation` is an active contract on the module's own UI rig and its `.adlc/qa/` context (no longer "Not in the
  MVP"). `sdet-architect`, `orchestrator`, the skill and the Cursor rule name the new evidence.
- Guard: a write outside the hook's cwd matches `approved_paths` from the file's git top-level, not its bare name (GRD-004
  refused an approved `.adlc/...` path while the session was in `ui-test/`).
- Tasks in progress: a code task past these states continues; at its next transition it needs the new packets/records.
  Regression records from 0.6.0 have no stamps: rerun `adlc regression --out`.
  The worktree digest counts untracked files: keep the task folder outside the candidate repo or git-ignored there
  (`.adlc-work/` in `.git/info/exclude`), or every later write makes the record stale. It covers only the checkout
  that holds the candidate report; when the rig and the changed code are in different repos, rerun after code changes.
- Still honour-system: a record with every field, or a packet naming an agent that never ran, can be typed by hand.
  These rules make a skipped suite or state an explicit act that review can see; they do not prove that a run happened.

## 0.6.0
- P3: feature and database-migration `TESTCASE_DESIGN` requires `design_readiness` (tests from the approved design).
  `cold-start` proves the refuse-then-accept. Human walk still `evals/cold-start.md`.
- `adlc start --id` is a **conductor** (next `--to`, packet hint, transition check). It does not walk the crew.
- `adlc clip -- <command>` runs noisy bash and returns CLIP-002 (remaining RTK-shaped hole).
- test-integrity: pytest and Go (`test_*.py`, `*_test.go`). diff-coverage reads cobertura `coverage.xml`.
- Q8 cluster request template in `evals/q8-local-stack.md`. Q9 answered: mosip-labs + marketplace + Cursor bootstrap.
- This repo carries `.adlc/` so ADLC Framework is an onboarded module.
- Cursor meter: `manifest --apply` stamps a `usage_mark` per transition; `adlc usage` FAILs USE-009 if a transition has no mark.
- Leaving DESIGN needs `packets/DESIGN.md` (PKT-001). Bug-fix IMPLEMENTATION_PLAN needs `evidence/reproduction.json` with exit_code != 0 (REP-001/002). The gate stamp is not enough.
- Docs: `adlc start` is a conductor; `ci/adlc.yml` is the spec (live `.github/workflows/` is not claimed).
- IMPLEMENTATION needs a non-empty `scope.approved_paths` (plan stamp is not a file list). Feature / dependency-upgrade review needs `evidence/dependency-security.json` (DEPSEC-001/002). `cold-start` checks `ci/adlc.yml` jobs (CS-005).
- Leaving SYSTEM_TEST_EXECUTION needs `evidence/system-tests.json` (SYS-001). The gate stamp is not a run.

## 0.5.0
- Honor-system holes closed: hooks deny `cat`/`type` of logs and reports and raw `mvn test`/`npm test`/`pytest`
  (GRD-007); Read of dump files or files over `read_max_bytes` (GRD-008). Cursor + Claude PreToolUse matcher `Read`.
- `manifest --to IMPLEMENTATION_REVIEW` / `FRESH_CONTEXT_REVIEW` / `SYSTEM_TEST_EXECUTION` (from review 2) needs
  `packets/<state>.md` (PKT-001..003). Fresh-context reviewer context ids must differ.
- `adlc task export|import` — portable task memory (manifest, packets, evidence JSON; logs stay behind).
- Q4 / Q5 recorded (ADR template; CodeQL + `adlc secrets` + module-named dependency scanner).
- Repo-root `.claude-plugin/marketplace.json` so the GitHub marketplace install resolves `./adlc`.

## 0.4.0
- Agent behaviour, not only the README: adapters + orchestrator + software-developer + sdet-architect now state
  the search / clip / hand-off loop (Read/Grep/Glob after `local-context.md`; `code_refs` on the manifest for QA).
- `adlc clip` (CLIP-001/002) digests a command log under `clip_max_chars`. `adlc run` prints the same digest.
  That is the ADLC Framework-owned equivalent of RTK for builds/tests; RTK stays optional for other bash.

## 0.3.0
- Cursor without an ADLC Framework clone: a module commits `templates/module-cursor/` as `.cursor/adlc.py`,
  `.cursor/hooks.json` and `.cursor/rules/adlc.mdc`. The bootstrap caches ADLC Framework under `~/.adlc/` (refreshed
  at most daily from mosip-labs `develop`), runs the same plugin-mode hooks (`adlc hook --cursor --plugin`), and
  serves the live rule (`python .cursor/adlc.py rule`). Offline: it never blocks; a broken core asks the user.
- `adlc hook --cursor`: Cursor payloads also carry `hook_event_name`, so the protocol is no longer guessed.

## 0.2.1
- Fix: the plugin did not load when installed from GitHub ("Failed to load marketplace ... cache-miss"). The marketplace
  catalog moves to the mosip-labs root (`.claude-plugin/marketplace.json`, plugin source `./adlc`); a relative source
  resolves against the repository root, so `./` installed the whole repository.
- **Modules must refresh `.claude/settings.json`** from `templates/module-claude-settings.json` (no `path`;
  `sparsePaths: [".claude-plugin", "adlc"]`).
- Fix: an install is an enabled install (no `defaultEnabled: false`). A local-scope install wrote that default as
  `false` into `.claude/settings.local.json`, which overrides the module's opt-in, so ADLC Framework stayed off.
- Silent outside repositories with `.adlc/` (no session note); the rails there already allowed everything.
- Knowledge: API TestRig run-configuration template (apitestrig.md §6b, used by the SDET at SYSTEM_TEST_EXECUTION);
  `-Dmodules` for partner-management-services is `partner` (the map said `pmp`).
- README: a machine installs the plugin once (`/plugin` or `claude plugin install adlc@mosip-labs`); Claude Code
  does not offer the install by itself.

## 0.2.0
First plugin release.
- Claude Code plugin with per-module opt-in (`.claude/settings.json`), active only in repositories with `.adlc/`.
- Guard rails in the plugin hooks (ADR-0007): commit / push / PR only after the gates pass; Bash and PowerShell.
- Task records in `<clone>/.adlc-work/tasks/`; each task records `adlc_version` (MAN-016 warns on drift).
- `discover`: long Windows paths, no local paths in drafts, `testcase_rules.id_key_from_input`.
