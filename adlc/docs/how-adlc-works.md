# How ADLC Framework works

ADLC Framework runs engineering work through one gated workflow. Specialist agents do the work, deterministic validators decide what a
command can decide, and people approve what leaves the machine. It is active in repositories that carry a `.adlc/` folder.

## What it takes as input
- **The request:** a story, bug or task. Every task links a GitHub issue or Jira item first; if there is none, ADLC Framework drafts one and
  creates it only when you approve, or you waive it with a reason.
- **Requirements:** the story, the design document (or an approved exception), and the OpenAPI contract where an API exists.
- **The module's `.adlc/` folder:** how this repository builds and tests, default paths, known issues, its test rig. It reaches
  the agents at the start of a session and in a small packet per state. A repository's own `CLAUDE.md` or `AGENTS.md` wins where it is more specific.
- **The code that actually runs:** agents read the source and dependencies rather than assume.

## Who acts at each stage

| Stage | Who acts | What comes out | Human part |
|---|---|---|---|
| Intake, input check | orchestrator | task type, risk tier, ticket | confirm or create the ticket |
| Requirements | requirement-analyst | numbered acceptance criteria (ACs), ambiguity list | answer open questions |
| Acceptance review | acceptance-reviewer | testable ACs, contradictions removed | |
| Impact, design | impact-analyst, solution-architect, plus API, database, UX and security specialists where relevant | impact map, options, ADR | approve material design |
| Test design and review | sdet-architect, testcase-designer, testcase-reviewer | tests from the ACs, before code exists | |
| Plan, repo ready | orchestrator | approved file paths, subtasks, branch | choose the base branch |
| Implementation | software-developer, database-engineer | code and unit tests, inside the approved paths | approve a change of scope |
| Validation and unit tests | validators | gate results with evidence | |
| Two code reviews | code-reviewer, then fresh-context-reviewer in a new context | findings | |
| System tests | sdet-architect, api-automation, ui-automation | the module's own suites on the branch build | name the environment |
| Quality gate, commit, PR | orchestrator, security-engineer | signed-off commit, PR | approve commit, push and PR |
| PR closeout | code-reviewer, failure-analyst | CI green, every comment answered | |
| Release, deployment | release-manager, devops-engineer | readiness, rollback plan | sign off; a person runs production |
| Knowledge, report | knowledge-curator, orchestrator | reviewed knowledge update, final report | approve the ticket closure comment |

Each task type walks the part of this path it needs (`core/workflows/`). Incidents and module onboarding take short paths.

## Where ACs, tests and reviews come from
- **ACs:** the requirement-analyst writes them from your story; it asks rather than inventing a business rule. Vague ACs are refused by a validator (`requirement-clarity`).
- **Test cases:** the SDET designs them from the ACs and the design, before the code exists, so the developer cannot shape them to fit the code. API test cases stay in the existing TestRig YAML and coverage matrix.
- **Agent-written tests are reviewed by:** testcase-reviewer (clarity, duplicates, expected results, AC mapping), then both code reviews. `test-integrity` and `expected-diff` block a removed or weakened test or a changed expected result without a person's approval.
- **Independence is checked, not promised:** a reviewer cannot be an author, the two reviews must run in different contexts, and an agent cannot be an approver (MAN-010, MAN-011).

## What the validators enforce
| Enforced by a command | Not enforced |
|---|---|
| State order, required gates, single-use human approvals | Whether a design is good: reviewers and you judge that |
| Every AC traced to code, tests and results on the branch | Correctness beyond what tests and reviews cover |
| Coverage of changed lines, secrets, DCO sign-off, changed files inside approved paths | Business truth of an AC you approved |
| Three repair attempts per track, then escalation | The content of a hand-written evidence record, beyond its required fields |
| Unit, system and regression evidence from `adlc run` | |

On a feature, leaving impact analysis for design also needs `integration_disposition`: the manifest lists each behaviour as reuse, extend, build, or none, and reuse or extend names a file and symbol the validator found in the task repo. Leaving repo-ready for implementation needs `dependencies_merged`: each hard dependency is a repository plus a commit SHA that git shows is an ancestor of the chosen base branch. An empty dependency list means there are none. A person supplies that SHA; a pull-request URL is not accepted. Other task types are not subject to the disposition rule. At commit, those two passes count only for the fields and commit they were checked against: `inputs_hash` must still match, and `checked_at_commit` must be the branch head when both are known. Editing the rows or the base branch after the stamp means the pass is no longer current. The same commit rule covers the gates that read the checkout (`build`, `unit_tests`, `diff_coverage`, `deterministic_validation`, `coding_standards`, `robustness`, `requirement_fit`, `test_integrity`, `migration_pairing`, `dependency_security`, `secrets`, `change_scope`): a PASS counts only when it was checked at each recorded repository's head, including a stamp named `gate:repository`. A recorded checkout whose head cannot be read does not pass. Review stamps are left as the reviewer's judgment. A hard dependency is checked against the upstream base before a local branch of the same name, and an entry that names no repository is not assumed to be the only checkout.

On an upgrade that moves the Java level, `adlc upgrade deps` reads the class-file version of every jar the module resolves, packages or downloads at container start, and the Java version of its image. The commit waits while one of the organisation's own jars is still built for the older Java, unless a person accepts it with a ticket.

**Coding standards:** ADLC Framework does not invent a style guide. It runs the checkers a repository already has (Spotless, Checkstyle, ESLint, Prettier) and requires a passing record. In a repository with none, only debug leftovers are checked. Onboarding then proposes a checker as a separate PR for the module owner, with a mode that checks only the lines a change touches.

## What a person must approve
Commit, push and PR. Creating or waiving a ticket and subtasks, and closure comments. Material design. A change outside the approved paths. A changed expected result. Filing an application bug. Waivers, each with a follow-up or an accepted reason. Leaving an escalation. Any deployment, which is non-production only.

Disabled for everyone: production deployment, force-push, merging a PR, deleting branches.

## Where to go next
[README](../README.md) for install and day-to-day use · [roles](agents-by-role.md) · `core/workflow.yaml` for the exact states and guards.
