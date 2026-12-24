# Claude profiles

Optional. Applies when a profile routes to Claude. Checked 2026-12-24; recheck during the monthly review.

## Which route pays

| Provider in `config.yaml` | Needs | Billed to |
|---|---|---|
| `claude-subscription-directsdk-experimental` (official plugin) | Claude Code CLI, logged in | The Pro or Max plan, then extra usage if the account allows it |
| `anthropic` with a login | Claude Max and purchased extra usage credits | Extra usage credits, not the plan |
| `anthropic` with `ANTHROPIC_API_KEY` | API key | API account, per token |

Never copy or read Claude credential files. `claude auth status` shows the login.

## Subscription plugin

- It drives the installed `claude` CLI. The aliases `opus`, `sonnet`, `haiku` and `fable` follow that
  CLI; full model IDs need a minimum version, which `audit` checks. After `claude update`, restart
  Hermes.
- It refuses to start when `ANTHROPIC_BASE_URL` or a Bedrock, Vertex or Foundry switch is set.
- Claude Code's own `CLAUDE.md` loading and memory are off on this route. Hermes decides what reaches the
  model: `SOUL.md`, its memory, and one project context type, which can be a project's `CLAUDE.md`.
- Past the plan limit it continues on paid extra usage and shows a notice. The plugin's `extra_usage`
  setting can ask first or stop instead.
- With several logins keep the pool strategy `fill_first`: the prompt cache belongs to one account.
- The plugin runs `claude update` once per plugin version. `DISABLE_AUTOUPDATER=1` stops that.

## Prompting

- Keep prompts that work. Anthropic's guides give text for specific behaviors; add it only for a
  behavior the user has seen.
- Remove requests to write out reasoning in the reply. They can be refused.
- Replace commands like "CRITICAL: you MUST use this tool" with a plain rule if a tool or skill is used too
  often. Anthropic documents this for Opus 4.5 and 4.6.
- Remove old style rules such as dropping grammar for brevity if the writing is hard to follow.
- Use effort first to control how much the model thinks, and prompt text only if that is not enough. Start
  at the model's default.
- Prompt, memory, skill and tool changes belong in a new session. Changing them mid-conversation loses
  the prompt cache and can cause a 400 error.

For `CLAUDE.md` and skills used by Claude Code itself, its own `/doctor prompt-audit` (2.1.283 or later)
does this review.

## Sources

- https://github.com/NousResearch/hermes-official-plugins/tree/main/claude-subscription-directsdk
- https://hermes-agent.nousresearch.com/docs/integrations/providers
- https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices
- https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-6
- https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-6
- https://code.claude.com/docs/en/memory
