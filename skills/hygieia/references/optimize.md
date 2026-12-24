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

Most bloat is a procedure sitting in memory or `SOUL.md`. Move it to a skill in the same profile: create
the skill, check that it loads, and only then remove the original with `apply`.

## Judging a finding

- **Duplicate:** keep the most specific wording, in the place the table gives.
- **Conflict:** ask the user which one is right unless one is clearly outdated. Never merge two
  opposite rules into a vague one.
- **Outdated:** verify against the current file, command or documentation before you call it stale.
  A missing path may be an unmounted drive.
- **Broken entry:** a memory entry that starts mid-sentence was probably split at a `§` in its own text.
  Rejoin it and write "section" instead.
- **Model rules:** compare what the user allows (providers, free or paid) with every model in the audit
  overview. The main model can comply while subagents, fallbacks or jobs don't. Without a fallback line, a
  scheduled job has nothing to switch to when its provider fails.
- **Jobs:** compare `hermes -p NAME cron list --all` with what `SOUL.md` and memory claim. Look for a paused or
  failing job behind a "refreshed daily", and for a running job whose output nobody gets.
- **Unused tools:** show that a toolset is unused before you propose to turn it off. For Kanban, run
  `hermes kanban --board SLUG list --assignee NAME --archived` for each board in `hermes kanban boards list --all`.
- **Prompt style:** change wording only for a behavior the user has actually seen. Working prompts
  don't need a rewrite because a new model came out.
- **Skills:** the trigger must fit in the part of the description the model sees, 60 characters unless
  `skills.index_desc_limit` is higher. Merge skills that
  serve the same trigger. Disable a skill only if the user agrees they don't need it.

## Reporting

Lead with the overall state in one or two sentences. Number the fixes you recommend, so the user can approve
them by number, and list what only the user can decide separately, each with a recommendation. Then say briefly
which findings you would `dismiss` and why, and what is not done. If a question to the user goes unanswered, change and
schedule nothing, and repeat it at the end of the report.

## Plan format

One plan changes one profile. Save it in a scratch or temporary directory.

```json
{
  "profile": "default",
  "changes": [
    {"file": "memories/USER.md", "old": "Sam often dictates messages.", "new": "", "reason": "duplicate"},
    {"file": "SOUL.md", "old": "exact current text", "new": "replacement", "reason": "why"},
    {"config": "compression.threshold", "old": 0.5, "new": 0.6, "reason": "why"},
    {"config": "agent.max_turns", "old": 40, "new": null, "reason": "back to the default"}
  ]
}
```

- Every change needs `old`, `new` and `reason`. The reason appears in the change list, so keep private
  details out of it.
- In a file, `old` must match exactly once. For identical entries, include neighboring text.
- To remove a memory entry, replace its full text with `""`. Separators are cleaned up. To remove a line
  from `SOUL.md`, include its line break in `old`.
- For a setting, `old` is the value in the profile's `config.yaml`, or `null` if it isn't there. `new`
  set to `null` removes it, so the default applies.
- A list such as `skills.disabled` is replaced as a whole. Start from the current one.
- Settings outside the tuning list in `scripts/hyg/changes.py` are refused. Give the user the
  `hermes -p NAME config set` command instead.
- A plan is applied completely or not at all. That includes the case where Hermes stores a value
  differently or changes another setting along with it.

## Measuring

Run `hermes -p NAME prompt-size --json` before and after, and compare `system_prompt.bytes`,
`skills_index.bytes` and `tools.json_bytes`. Turning off toolsets the profile never uses often saves more
than all text edits together: `hermes -p NAME tools list`, then `tools disable NAME` (undo: `tools enable`).
For quality, try two or three of the user's real requests in a new session. If a smaller prompt behaves
worse, roll it back.
