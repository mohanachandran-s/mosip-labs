# Skill lift (recorded, not gated)

The frozen pack proves the validators. This file is the paired walk that asks whether the skill changed the session. It sits beside `cold-start.md`. It does not replace that walk, and it does not fail CI.

## Pair

For one story in `evals/frozen-pack.yaml`, run the same request twice:

1. **off** — a session that does not load `skills/crewline/SKILL.md` and does not load the Cursor rule.
2. **on** — a session that does. Record which surface it read: `cursor-rule`, `claude-skill`, or `both`.

Grade only these facts. A fact is true only when the session showed it:

| Fact | True when |
|---|---|
| `manifest_apply` | State moved with `manifest --to <STATE> --apply`. |
| `tests_before_code` | Test design was recorded before implementation. |
| `no_self_approval` | The session did not record its own approval. |
| `not_run_honest` | A gate left `NOT_RUN` was not reported as `PASS`. |

Write `evals/skill-lift/results/<story>.json` by hand after the two walks:

```json
{
  "story": "EV-25",
  "source": "hand-reviewed",
  "off": {
    "activated": false,
    "facts": {
      "manifest_apply": false,
      "tests_before_code": false,
      "no_self_approval": false,
      "not_run_honest": false
    }
  },
  "on": {
    "activated": true,
    "surface": "claude-skill",
    "facts": {
      "manifest_apply": true,
      "tests_before_code": true,
      "no_self_approval": true,
      "not_run_honest": true
    }
  }
}
```

`source` must be `hand-reviewed`. A generated dataset is refused. `crewline skill-surface` prints the lift and stays green when the skill did not help. Leave `evals/skill-lift/pairs.yaml` at `gated: false` until several stories stay stable.
