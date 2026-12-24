# Upgrade check

`hermes update` already backs up, updates and migrates. This check adds what it can't know: whether the
user's own instructions and settings still fit.

## Before

1. `hermes update --check`, then `hermes update --plan`. Both change nothing.
2. Read the release notes between the installed and the new version. Look for changed defaults, renamed
   or removed settings, and features the user relies on.
3. Run `audit --json` and keep the output for comparison.
4. Make sure a backup will exist: `updates.pre_update_backup` (default `quick`), or
   `hermes update --backup` for a full one.

The user runs the update. Don't start it yourself unless they ask.

## After

Run these for each profile, with `hermes -p NAME`:

1. `config check` shows missing or outdated settings. `config migrate` fixes them, if the user agrees.
2. `doctor` checks the install, `cron doctor` the scheduled jobs.
3. `skills list-modified` lists bundled skills the user edited. Updates skip those, so they can be
   out of date: compare with `skills diff NAME`.
4. `plugins list` and one short test message confirm the provider still answers.

Also run `hermes update --check-state-compat` once, and `audit` again. Compare with the output from
before. Report what changed, what broke, and what to do, with the most urgent first.
