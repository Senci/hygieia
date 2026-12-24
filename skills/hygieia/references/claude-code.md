# Claude profiles

Optional. Applies when a profile routes to Claude. Checked 2026-12-24; recheck during the monthly review.

## Which route pays

| Provider in `config.yaml` | Needs | Billed to |
|---|---|---|
| `claude-subscription-directsdk-experimental` (official plugin) | Claude Code CLI, logged in | The Pro or Max plan |
| `anthropic` with a login | Claude Max and purchased extra usage credits | Extra usage credits, not the plan |
| `anthropic` with `ANTHROPIC_API_KEY` | API key | API account, per token |

Never copy or read Claude credential files. `claude auth status` shows the login.

## Subscription plugin

- It drives the installed `claude` CLI. The aliases `opus`, `sonnet`, `haiku` and `fable` follow that
  CLI; full model IDs need a minimum version, which `audit` checks. After `claude update`, restart
  Hermes.
- It refuses to start when `ANTHROPIC_BASE_URL` or a Bedrock, Vertex or Foundry switch is set.
- `CLAUDE.md` files and Claude Code's own memory are off on this route. Only Hermes' `SOUL.md`, memory
  and project context reach the model, so put rules there.
- With several logins keep the pool strategy `fill_first`: the prompt cache belongs to one account.
- The CLI updates itself once per plugin version. `DISABLE_AUTOUPDATER=1` stops that.

## Prompting

- Keep prompts that work. Anthropic's guides give text for specific behaviors; add it only for a
  behavior the user has seen.
- Remove requests to write out reasoning in the reply. They can be refused.
- Replace all-caps commands and "if in doubt, use X" with plain rules. Current models follow plain
  rules and overreact to emphasis.
- Remove old style rules such as dropping grammar for brevity if the writing is hard to follow.
- Use effort, not prompt text, to control how much the model thinks. Start at the model's default.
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
