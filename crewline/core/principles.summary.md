# Principles, short form

Read this instead of `core/principles.md` during a task. Open the full file only when a rule here is not enough.

- One workflow. State moves only through `crewline manifest --to STATE --apply`.
- Validators decide gates. A hand-written PASS does not count.
- The human approves. An agent cannot approve for itself.
- Tests come from acceptance criteria, not from the code just written.
- A refactor preserves behaviour. A bug-fix starts from a failing test.
- Commit with `git commit -s` and no `Co-authored-by`. The sign-off is the human author's DCO. The harness attribution trailer is refused because DCO checks that author.
- Do not paste logs. `crewline run` and `crewline clip` keep them.
- Do not hand-edit `task-manifest.json`.
- Stop at the budget. Compact or start a fresh subagent instead of sending the same one more context.
- Scope is the approved paths. A file outside them is a new approval, not an edit.
