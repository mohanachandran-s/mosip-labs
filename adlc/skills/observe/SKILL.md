---
name: observe
description: "Watch a running ADLC Framework work session from a separate session in the ADLC Framework checkout: read its transcript with `adlc observe`, find ADLC Framework bugs and gaps, fix them on an ADLC Framework branch with tests, and report. Use when the person asks to watch, monitor or review an ADLC Framework session (`/adlc:observe <session id>`)."
---

# ADLC Framework observer

Core: `${CLAUDE_PLUGIN_ROOT}`. You are the watcher, not the work session. You run in the ADLC Framework checkout, in your own
session, so your tokens stay out of the task's budget and the work session never acts on what you find mid-task.

## Start

1. The argument is the work session id (or its transcript `.jsonl`). For orientation, `adlc observe <id> --since <N>
   --no-mark` from a recent line (a long session runs to thousands of lines, and the digest prints every turn): task,
   state, what has run. Then `adlc observe <id>` sets the mark.
2. Watch with a monitor: `adlc observe <id> --follow` prints a line each time new turns go quiet. Re-arm it when it
   expires. Do not poll the transcript yourself.
3. On each line: `adlc observe <id>`. It prints only the turns since the mark, with signals first (an ADLC Framework
   BLOCK by rule id, a guard denial, a crash, a killed or failed run, a usage limit, a denied permission, `source
   <file>.py` when the agent opened ADLC Framework's own code, a question to the person). A question is printed whole; other
   turns are cut, so read a cut one with `--since <line> --no-mark --width 20000`.

## Sort what you see (core/operating-prompt.md L)

| Seen | It is | Do |
|---|---|---|
| a block the product deserved | right | nothing in ADLC Framework; note it if the remediation text misled the agent |
| a block on something correct | wrong (an ADLC Framework bug) | fix it here; tell the person the work session needs an attributed gate exception meanwhile |
| a step the gate needs and no command or rule for it | missing | add the command or the rule here; tell the person what to answer the work session |
| the agent reading ADLC Framework source, guessing flags, retrying a command | unclear output | make the message or `--next` name the command |

## Fix

- One finding, one change, a test that fails without it. A fix that relaxes a check also has a test that the real
  problem still blocks. CHANGELOG line, saying relaxes or tightens.
- `py_compile` every validator edit at once: the work session may run this checkout live. Prefer the Edit tool to a
  shell heredoc for code with backslashes.
- `git commit -s`, no co-author trailer; push to the ADLC Framework PR branch the person names; one PR comment per commit.
- Never edit the work session's repository, task folder or manifest, and never answer its questions for the person.
  Tell the person what to answer.
- A fix reaches the running task only when the person runs `adlc version --ack` there at a state boundary.

## Report

After each review: what the work session did, the ADLC Framework findings (id, fixed in which commit, or open), and any
question it is waiting on with the answer you suggest. Keep a findings log in the ADLC Framework repository if the person
names one.
