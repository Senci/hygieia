# Hygieia

![Hygieia: the goddess of health feeds her snake while profiles pass through a check](docs/assets/cover.jpg)

[![CI](https://img.shields.io/github/actions/workflow/status/Senci/hygieia/ci.yml?branch=main&label=CI&labelColor=1e1033&style=flat-square)](https://github.com/Senci/hygieia/actions/workflows/ci.yml)
[![Hermes 1.1 or newer](https://img.shields.io/badge/Hermes-%3E=_1.1-8b5cf6?labelColor=1e1033&style=flat-square)](https://github.com/NousResearch/hermes-agent)
[![MIT license](https://img.shields.io/badge/license-MIT-8b5cf6?labelColor=1e1033&style=flat-square)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Senci/hygieia?labelColor=1e1033&color=8b5cf6&style=flat-square)](#star-history)

**A maintenance skill for Hermes Agent: it audits every profile's configuration, instructions, memory and skills, and applies what you approve.**

> Hygieia is the Greek goddess of health, and the root of the word *hygiene*. Prompts need washing too.

[Install](#install) | [Use](#use) | [Settings](#settings) | [How it works](#how-it-works) | [Safety](#safety-and-privacy) | [Troubleshooting](#limits-and-troubleshooting) | [Docs](#documentation) | [Development](#development)

## What it does

Hygieia proposes a smaller and more consistent setup. Nothing changes without your approval, and every change has a backup
and an undo. It works with any model provider, with extra checks for profiles that use Claude.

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

As a single copy, installed by Hermes:

```sh
hermes -p default skills install Senci/hygieia/skills/hygieia
```

Or from a clone, which several profiles can share:

```sh
git clone https://github.com/Senci/hygieia ~/hygieia
hermes -p default config get skills.external_dirs           # keep any folders already listed
hermes -p default config set skills.external_dirs '["~/hygieia/skills"]'
```

To uninstall, first [turn the schedules off](#settings), then run `hermes -p default skills uninstall hygieia` or remove
the folder from `skills.external_dirs`. Backups stay in `hygieia/` inside each profile's home until you delete them.

## Use

Start a new session in the default profile and ask:

> Audit my Hermes setup.

The agent shows a plan before it changes anything. The script also works without an agent:

```sh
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

## Settings

The settings control two optional reviews. Nothing is scheduled until you run `schedule --yes`. It creates native Hermes
cron jobs, which run while the Hermes gateway runs.

| Key in `skills.config.hygieia` | Default | Meaning |
|---|---|---|
| `weekly` | `0 9 * * 1` | the audit without a model, so it costs no tokens. After the first report it mentions only what is new, or that the Hermes version changed |
| `monthly` | `0 10 1 * *` | an agent compares your setup with current documentation and makes at most five suggestions. It is told to change nothing, and it uses tokens |
| `deliver` | `local` | `local` saves reports to a file. `bot-chat` costs one agent turn per report. A messenger must be connected first |

The times are five-field cron expressions, and an empty value turns a job off:

```sh
hermes -p default config set skills.config.hygieia.weekly "0 7 * * 5"
hermes -p default config set skills.config.hygieia.monthly ""
```

Hermes notes that it doesn't recognize these keys and saves them anyway. Run `schedule --yes` again after a change. The
Desktop Inbox doesn't work here, because Hermes refuses it for jobs without a model.

## How it works

```mermaid
flowchart LR
  A["Script finds<br/>candidates"] --> B["Agent reads<br/>and judges"]
  B --> C["Plan"]
  C -- "you approve" --> D["Backup, then apply"]
  D --> E["Rollback<br/>any time"]
```

It could have been something else:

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

## Safety and privacy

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

## Limits and troubleshooting

- Duplicates and conflicts are matched by shared words. Paraphrases are missed, and some matches are wrong.
- Project instructions are checked for a profile's fixed `terminal.cwd`, or the folder given with `--cwd`.
- Job prompts are checked only for credentials and missing paths. The agent reads the rest.
- Not checked by the script: external memory providers, plugin skills, project skills, chat-channel prompts
  and remote config backends.
- Nothing is said about paths on a drive that isn't mounted.
- The report shows values you set. For built-in defaults use `hermes config get`.
- The Claude version table is a snapshot. The monthly review checks whether it is outdated.
- Terminal backends such as Docker or SSH can't see the Hermes home on the host.

## Documentation

| Document | Read this when you want to |
|---|---|
| [SKILL.md](skills/hygieia/SKILL.md) | see exactly what the agent is told |
| [optimize.md](skills/hygieia/references/optimize.md) | write or read a plan |
| [precedence.md](skills/hygieia/references/precedence.md) | know which setting or instruction wins |
| [upgrade.md](skills/hygieia/references/upgrade.md) | check a setup around a Hermes upgrade |
| [claude-code.md](skills/hygieia/references/claude-code.md) | understand the extra checks for Claude |
| [research.md](skills/hygieia/references/research.md) | see what the monthly review does |

## Development

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
ruff check . && ruff format --check . && pytest
HYGIEIA_REAL_HERMES=1 pytest tests/test_real_hermes.py   # uses the installed hermes in a throwaway home
```

## The family

Seven projects for [Hermes Agent](https://github.com/NousResearch/hermes-agent), one purple aesthetic.

| Project | What it does |
|---|---|
| [Kanban Graph](https://github.com/Senci/hermes-kanban-graph) | Live dependency graph of your kanban boards |
| [Logbuch](https://github.com/Senci/hermes-logbuch) | Your sessions, ranked by value, with a weekly digest |
| [Mergeable](https://github.com/Senci/hermes-mergeable) | GitLab merge requests and Renovate audits |
| [Lavish Status](https://github.com/Senci/hermes-lavish-status) | Status bar badge for reviews that wait on you |
| [Epeios](https://github.com/Senci/hermes-epeios) | Turns ideas into tested Svelte apps |
| [Pyrakmon](https://github.com/Senci/pyrakmon) | SVG drawing and laser preparation |
| **Hygieia** (you are here) | Audits and trims a Hermes setup |

## Star history

One chart for the whole family. A star moves the line.

<a href="https://star-history.com/#Senci/hermes-kanban-graph&Senci/hermes-logbuch&Senci/hermes-mergeable&Senci/hermes-lavish-status&Senci/hermes-epeios&Senci/pyrakmon&Senci/hygieia&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=Senci/hermes-kanban-graph,Senci/hermes-logbuch,Senci/hermes-mergeable,Senci/hermes-lavish-status,Senci/hermes-epeios,Senci/pyrakmon,Senci/hygieia&type=Date&theme=dark">
    <img alt="Star history of the seven projects" src="https://api.star-history.com/svg?repos=Senci/hermes-kanban-graph,Senci/hermes-logbuch,Senci/hermes-mergeable,Senci/hermes-lavish-status,Senci/hermes-epeios,Senci/pyrakmon,Senci/hygieia&type=Date">
  </picture>
</a>

## License

[MIT](LICENSE).
