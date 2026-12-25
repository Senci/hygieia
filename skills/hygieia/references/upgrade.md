# Upgrade check

`hermes update` takes a snapshot, updates and migrates. Desktop packages, Docker, Nix and Termux update
differently (see https://hermes-agent.nousresearch.com/docs/getting-started/updating). This check adds what
the update can't know: whether the user's own instructions and settings still fit.

## Before

1. `hermes update --check`, then `hermes update --plan`. Both change nothing.
2. Read the release notes between the installed and the new version. Look for changed defaults, renamed
   or removed settings, and features the user relies on.
3. Save the findings for comparison, in a scratch folder: `audit --json > before.json`. Don't read the file, it
   is long.
4. Make sure a backup will exist: `updates.pre_update_backup` (default `quick`), or
   `hermes update --backup` for a full one.

The user runs the update. Don't start it yourself unless they ask.

## After

If nothing was prepared before, start by reading the release notes for the new version, and skip the
comparison at the end. Run these for each profile, with `hermes -p NAME`:

1. `config check` shows missing or outdated settings. Ignore its long list of optional variables. `config migrate` fixes them, if the user agrees.
2. `doctor` checks the install, `cron doctor` the scheduled jobs.
3. `skills list-modified` lists bundled skills the user edited. Updates skip those, so they can be
   out of date: compare with `skills diff NAME`.
4. `plugins list --plain --no-bundled` shows plugins the update turned off because they no longer fit. If a memory plugin is
   among them, Hermes falls back to built-in memory: check `memory status`.
5. One short test message confirms that the provider still answers.

Also run `hermes update --check-state-compat` once, and `audit --since before.json`, which lists
only what is new or gone. Report what changed, what broke, and what to do, with the most urgent first.
