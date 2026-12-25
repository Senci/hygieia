# Hygieia

![Hygieia](docs/assets/cover.jpg)

A maintenance skill for [Hermes Agent](https://github.com/NousResearch/hermes-agent). It audits every
profile's (agent's) configuration, instructions, memory and skills, proposes a smaller and more consistent
setup, and applies what you approve, with a backup and an undo.

Works with any model provider. Extra checks run for profiles that use Claude.

## What it finds

| Area | Findings |
|---|---|
| Configuration | Invalid YAML, plaintext credentials, values overridden by managed scope, unset variables, missing working directory, readable secret files |
| Instructions and memory | Repeated statements, possible contradictions, paths that no longer exist, credentials in prompts, files that are cut off or never loaded, memory near its limit |
| Skills | Same name twice, near-identical bodies, cut-off descriptions, invalid frontmatter, broken links, credentials in skill files, missing shared folders, copies that drifted between profiles |
| Scheduled jobs | Last run failed or was not delivered, also for paused jobs; credentials and missing paths in job prompts |
| Claude (optional) | Missing or outdated CLI for the chosen model, conflicting environment, login pool strategy, which route bills what, requests for reasoning that models can refuse |

It also lists each profile's models, including those of subagents, fallbacks and jobs, and the size of its
always-loaded text. Part of a report:

```text
  default: nous / some-model (set by user)
    soul 59, memory 1,846, user 109, skill_index_estimate 81; 1 skill; memory: built-in
    delegation: openrouter / another-model

6 problems (1 medium, 5 low):

MEDIUM duplicate-statement
       [default] memories/USER.md:1, memories/USER.md:3: 2 statements with nearly the same wording
       -> Keep one if they agree. If they differ in meaning, find out which is right.
LOW    job-failed
       [default] cron/jobs.json: news-digest: its last run failed, and it is switched off
       -> See `hermes -p PROFILE cron list --all`, then repair, resume or remove it.
```

The script finds candidates. The agent then reads the cited lines, dismisses false positives and looks
for what a script can't see, such as vague or outdated rules.

## Install

Needs Hermes 1.1 or newer. Python 3.11+ and ruamel.yaml come with Hermes.

Install it in the default profile, because only that one can audit all profiles. The commands name it with
`-p default`: without that, `hermes` uses the profile you last selected with `hermes profile use`.

From a clone, which also lets several profiles share one copy:

```bash
git clone https://github.com/Senci/hygieia ~/hygieia
hermes -p default config get skills.external_dirs           # keep any folders already listed
hermes -p default config set skills.external_dirs '["~/hygieia/skills"]'
```

Or as a single copy, installed by Hermes:

```bash
hermes -p default skills install Senci/hygieia/skills/hygieia
```

Start a new session in the default profile, then ask: *"Audit my Hermes setup."*

To uninstall, first turn the schedules off (below), then run `hermes -p default skills uninstall hygieia` or remove
the folder from `skills.external_dirs`. Backups stay in `hygieia/` inside each profile's home until you
delete them.

## Use without an agent

```bash
cd ~/hygieia/skills/hygieia/scripts           # any Python 3.11+; it borrows ruamel.yaml from Hermes
python3 hygieia.py audit                      # all profiles; or --profile NAME
python3 hygieia.py audit --json > before.json # save it, and later see what changed: audit --since before.json
python3 hygieia.py audit --cwd ~/my-project   # include that project's AGENTS.md or CLAUDE.md
python3 hygieia.py dismiss skill-long --reason "fine as it is"   # stop reporting it; --undo reverts
python3 hygieia.py apply plan.json            # preview; add --yes to apply
python3 hygieia.py rollback                   # list changes; add an ID and --yes to undo
python3 hygieia.py schedule                   # preview; add --yes to create the jobs
```

The plan format is in [optimize.md](skills/hygieia/references/optimize.md).

## Scheduled reviews

Nothing is scheduled until you run `schedule --yes`. It creates two native Hermes cron jobs, which run while
the Hermes gateway runs:

- **Weekly hygiene** runs the audit without a model, so it costs no tokens. The first report lists everything you
  haven't dismissed, later ones only what is new, and otherwise it stays silent. It also tells you when the Hermes version
  changed, so you can ask for the upgrade check.
- **Monthly research** starts an agent that compares your setup with current documentation and reports at
  most five suggestions. It is instructed to change nothing, and it uses tokens.

```bash
hermes -p default config set skills.config.hygieia.weekly "0 7 * * 5"   # five-field cron expression
hermes -p default config set skills.config.hygieia.monthly ""           # empty turns a job off
hermes -p default config set skills.config.hygieia.deliver bot-chat     # default: local
```

`local` only saves reports to a file. `bot-chat` costs one agent turn per report, and a messenger needs to be
connected first. The Desktop Inbox doesn't work here, because Hermes refuses it for jobs without a model.

Hermes notes that it doesn't recognize these keys and saves them anyway. Run `schedule --yes` again after
changing a setting. It creates, edits or removes the jobs to match.

## Safety

- `audit` only reads. It doesn't start Hermes, and for Claude subscription profiles it runs
  `claude --version`. With `--new`, which the weekly job uses, it also asks for the Hermes version and
  stores what it reported.
- Reports name files, lines, settings, skills, jobs and models. They don't contain memory text, instructions or secret values. Of `.env`
  the script keeps only variable names, and it never opens `auth.json`. Previews of `apply` do show the
  text that would change.
- `apply`, `rollback` and `schedule` preview by default. `dismiss` only stores which findings you accept and
  why. Findings rated high, such as credentials, can't be dismissed.
- A plan changes one profile. If a step fails, the earlier ones are undone. Applying a plan twice has no
  further effect.
- Every change stores a private backup first. Rollback restores files byte for byte, including
  `config.yaml`, and refuses if you edited them later. Backups keep the text you removed, also in
  `hermes profile export` and clones. Delete a folder in `hygieia/changes/` to purge it.
- If another session edits a file during `apply`, that edit is kept, and Hygieia tells you what it could
  not undo.
- `apply` can edit `SOUL.md`, the two memory files, and a fixed list of settings that trade cost, speed
  and context. Credentials, approvals, security settings, endpoints, hooks, plugins, MCP servers, the main
  model, managed keys and symlinked files are refused.
- Run from a named profile, it works on that profile only. This prevents mix-ups. It is not a sandbox:
  an agent with terminal access can read whatever your user can.

## Design

| Option | Why not |
|---|---|
| Plugin or MCP server | Adds tool schemas to every prompt, which is the bloat this is meant to reduce |
| Prompt-only skill | Results vary between runs, and every audit costs tokens |
| Standalone CLI package | Another install and dependency set; can't judge meaning |
| Importing Hermes internals | Breaks between releases |
| Calling `hermes` for the audit | Its commands write caches and logs, and can edit `config.yaml` in a new home |

So Hygieia is one skill: short instructions, references that load only when needed, and a small script
whose only dependency, ruamel.yaml, Hermes already includes. It leaves to Hermes what Hermes already does: skill
edits and archiving (`skill_manage`, `hermes curator`), config writes (`hermes config`), scheduling
(`hermes cron`), health checks (`hermes doctor`) and full backups (`hermes backup`).

To add a check, write a generator in `hyg/audit.py` and add it to `CHECKS`. For another provider, add
one to `PROVIDER_CHECKS` in `hyg/providers.py`.

## Limitations

- Duplicates and conflicts are matched by shared words. Paraphrases are missed, and some matches are wrong.
- Project instructions are checked for a profile's fixed `terminal.cwd`, or the folder given with `--cwd`.
- Job prompts are checked only for credentials and missing paths. The agent reads the rest.
- Not checked by the script: external memory providers, plugin skills, project skills, chat-channel prompts
  and remote config backends.
- Nothing is said about paths on a drive that isn't mounted.
- The report shows values you set. For built-in defaults use `hermes config get`.
- The Claude version table is a snapshot. The monthly review checks whether it is outdated.
- Terminal backends such as Docker or SSH can't see the Hermes home on the host.

## Development

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
ruff check . && ruff format --check . && pytest
HYGIEIA_REAL_HERMES=1 pytest tests/test_real_hermes.py   # uses the installed hermes in a throwaway home
```

## License

[MIT](LICENSE)
