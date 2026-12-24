# Optimize

Goal: the smallest prompt that still gets the behavior the user wants. Remove before you add. Keep
a rule if the user would notice it missing.

## Where guidance belongs

| Kind | Place | Loaded |
|---|---|---|
| Identity, tone, rules for every task | `SOUL.md` | Every session |
| Facts about the user | `memories/USER.md` | Every session |
| Facts about the environment that matter in every session | `memories/MEMORY.md` | Every session |
| Rules for one project | `AGENTS.md` in that project | Sessions in that folder |
| How to do a kind of task | A skill | When the task comes up |
| Something that must always hold | Config, hook or permission | Enforced, not suggested |

Most bloat is a procedure sitting in memory or `SOUL.md`. Move it to a skill.

## Judging a finding

- **Duplicate:** keep the most specific wording, in the place the table gives.
- **Conflict:** ask the user which one is right unless one is clearly outdated. Never merge two
  opposite rules into a vague one.
- **Outdated:** verify against the current file, command or documentation before you call it stale.
  A missing path may be an unmounted drive.
- **Prompt style:** change wording only for a behavior the user has actually seen. Working prompts
  don't need a rewrite because a new model came out.
- **Skills:** the trigger must fit in the first 60 characters of the description. Merge skills that
  serve the same trigger. Disable a skill only if the user agrees they don't need it.

## Plan format

One plan changes one profile. Save it outside the Hermes home, for example in the scratch directory.

```json
{
  "profile": "default",
  "changes": [
    {"file": "memories/USER.md", "old": "Sam often dictates messages.", "new": "", "reason": "duplicate"},
    {"file": "SOUL.md", "old": "exact current text", "new": "replacement", "reason": "why"},
    {"config": "compression.threshold", "value": 0.6, "reason": "why"},
    {"config": "agent.some_key", "unset": true, "reason": "back to the default"}
  ]
}
```

- `old` must match exactly once. For identical entries, include neighboring text.
- To remove a memory entry, replace its full text with `""`. Separators are cleaned up.
- Config goes through `hermes config set`. It stores an unknown key with only a warning, so check
  the key in the documentation first. It also turns the text `none` into null, so `apply` refuses it.
- A skills list such as `skills.disabled` is replaced as a whole. Start from the current list.

## Measuring

Run `hermes -p NAME prompt-size --json` before and after, and compare `system_prompt.bytes`,
`skills_index.bytes` and `tools.json_bytes`. Tool schemas are often the largest part; toolsets the
profile never uses are the cheapest thing to turn off (`hermes tools`). For quality, try two or three
of the user's real requests in a new session. A smaller prompt that behaves worse is not an
improvement: roll it back.
