# Configuration precedence

Checked against Hermes 1.1.0 (docs and source), 2026-12-24.

## Settings, highest first

1. Command-line flags, for that run only
2. Managed scope: `/etc/hermes/config.yaml`, or the folder in `HERMES_MANAGED_DIR`
3. The profile's `config.yaml`
4. Environment variables, for settings that have one
5. Built-in defaults

A few variables override `config.yaml` instead, such as `HERMES_TIMEZONE` and `HERMES_LANGUAGE`. Check the
setting's documentation when a value seems ignored.

Merging is per leaf: pinning `model.default` leaves the rest of `model` to the user. An empty section
(`terminal:` with nothing under it) is ignored and doesn't erase defaults. For variables, the managed
`.env` wins over the profile's `.env`, which wins over the shell.

`audit` shows whether the model comes from `managed`, `user` or `default`. For any other setting,
`hermes -p NAME config get KEY` prints the resolved value with defaults.

## Profiles do not inherit

The default profile lives in the Hermes home itself, named profiles in `profiles/NAME/`. A named
profile never falls back to the default profile's `config.yaml`, `SOUL.md`, memory or skills. A clone
is a one-time copy, so clones drift apart.

What is shared:

- Managed scope applies to every profile.
- OAuth logins: a profile without its own login for a provider reads the default profile's.
- Folders listed in `skills.external_dirs` or `skills.create_dir`, when several profiles list them.
- `HOME`, and so the logins of tools like `git` and `claude`, unless `terminal.home_mode: profile`.

## Instructions

- `agent.system_prompt`, `agent.environment_hint` and `agent.coding_instructions` in `config.yaml` add text
  too. A chosen `display.personality` replaces `agent.system_prompt`.
- `SOUL.md` comes only from the profile home, never from the working directory.
- One project context type loads: `.hermes.md` or `HERMES.md` (nearest, up to the git root), then
  `AGENTS.md` (all of them from the git root down to the working directory), then `CLAUDE.md`, then
  `.cursorrules` and `.cursor/rules/*.mdc`. `AGENTS.override.md` replaces the `AGENTS.md` beside it.
- That is the start of a session. Context files in subfolders load later, when the agent works there.
- Files are cut above `context_file_max_chars`. Without that setting the limit grows with the model's
  context window, from 20,000 characters.
- Memory is read at session start and again after a compression. Edits don't appear before that.

## Skills with the same name

Project, then the profile's `skills/`, then `skills.create_dir`, then `skills.external_dirs` in order.
The first wins. Inside one folder, identical copies are fine, but two different skills with one name can't
be loaded by name.

## Models

A cron job uses its own pinned model, then `cron.model`, then the profile's model. Auxiliary tasks set
to `auto` use the profile's main model. An explicit entry in `auxiliary` or `fallback_providers` stays
on its own provider when the main one changes, so check those after a switch.
