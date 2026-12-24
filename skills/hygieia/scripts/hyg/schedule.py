"""Make native Hermes cron jobs match the skill settings.

The weekly job is a script without a model: no tokens, and no message unless something new
turned up. The monthly job starts an agent with this skill, because research needs judgement.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from .changes import ChangeError, confirm_native_target, run_hermes, write
from .home import Profile, read_text

SCRIPT = Path(__file__).resolve().parents[1] / "hygieia.py"
WRAPPER = "hygieia-weekly.py"
MONTHLY_PROMPT = (
    "Use the hygieia skill to do its monthly research review, following references/research.md. "
    "Only report; change nothing. Reply with only [SILENT] if you could read every source and "
    "nothing is worth changing. If a source failed, say which."
)
DEFAULTS = {"weekly": "0 9 * * 1", "monthly": "0 10 1 * *", "deliver": "local"}


def settings(profile: Profile) -> dict[str, str]:
    """skills.config.hygieia.*, where an empty schedule turns that job off."""
    configured = profile.get("skills.config.hygieia", {})
    configured = configured if isinstance(configured, dict) else {}
    values = {key: configured.get(key, default) for key, default in DEFAULTS.items()}
    values = {key: str(value or "").strip() for key, value in values.items()}
    for key in ("weekly", "monthly"):
        if values[key] and len(values[key].split()) != 5:
            raise ChangeError(f"skills.config.hygieia.{key} must be a cron expression or empty")
    return values


def existing_jobs(profile: Profile) -> list[dict]:
    """All cron jobs. Refuses to guess, because a miss would create duplicates."""
    path = profile.path / "cron" / "jobs.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        jobs = data.get("jobs", []) if isinstance(data, dict) else data
        if isinstance(jobs, dict):  # Hermes also accepts a mapping by ID
            jobs = [{"id": key, **job} for key, job in jobs.items() if isinstance(job, dict)]
        return [job for job in jobs if isinstance(job, dict) and job.get("id")]
    except (OSError, ValueError, TypeError):
        raise ChangeError("cron/jobs.json is unreadable; run `hermes cron doctor`") from None


def wrapper(profile: Profile) -> str:
    """Hermes only runs cron scripts from the profile's scripts/ folder, so point there."""
    argv = [str(SCRIPT), "audit", "--new", "--home", str(profile.path)]
    return (
        "# Written by Hygieia. Remove with: hygieia.py schedule, after emptying the setting.\n"
        "import runpy\nimport sys\n\n"
        f"sys.argv = {argv!r}\n"
        'runpy.run_path(sys.argv[0], run_name="__main__")\n'
    )


def plan(profile: Profile) -> list[list[str]]:
    """The `hermes` commands that bring the jobs in line with the settings."""
    wanted, jobs, commands = settings(profile), existing_jobs(profile), []
    deliver = wanted["deliver"] or DEFAULTS["deliver"]
    for kind, prompt, options in (
        ("weekly", "", ["--no-agent", "--script", WRAPPER]),
        # Continuity shows each run its previous report, so it does not repeat itself.
        ("monthly", MONTHLY_PROMPT, ["--skill", "hygieia", "--continuity"]),
    ):
        name, expression = f"hygieia-{kind}", wanted[kind]
        found = [job for job in jobs if job.get("name") == name]
        keep = 1 if expression else 0
        commands += [["cron", "remove", job["id"]] for job in found[keep:]]
        if found and expression:
            job = found[0]
            schedule = job.get("schedule")
            current = schedule.get("expr") if isinstance(schedule, dict) else schedule
            state = (current, job.get("deliver"), job.get("prompt") or "")
            if state != (expression, deliver, prompt):
                change = ["--schedule", expression, "--deliver", deliver]
                change += ["--prompt", prompt] if prompt else []
                commands.append(["cron", "edit", job["id"], *change])
        elif expression:
            text = [prompt] if prompt else []
            flags = ["--name", name, "--deliver", deliver, *options]
            commands.append(["cron", "create", expression, *text, *flags])
    return commands


def schedule(profile: Profile, confirm: bool) -> str:
    commands = plan(profile)
    script = profile.path / "scripts" / WRAPPER
    needs_script = bool(settings(profile)["weekly"])
    stale = needs_script and read_text(script) != wrapper(profile)
    names = {"hygieia-weekly", "hygieia-monthly"}
    mine = [job for job in existing_jobs(profile) if job.get("name") in names]
    paused = [f"{job['name']} is paused." for job in mine if job.get("enabled") is False]
    if not commands and not stale and needs_script == script.exists():
        return "\n".join(["Scheduled jobs already match the settings.", *paused])
    shown = [shlex.join(["hermes", "-p", profile.name, *command]) for command in commands]
    if stale:
        shown.insert(0, f"write {script}")
    elif script.exists() and not needs_script:
        shown.append(f"delete {script}")
    if not confirm:
        return "\n".join(["Would run:", *shown, *paused, "Preview only. Add --yes."])
    confirm_native_target(profile)
    if stale:
        script.parent.mkdir(exist_ok=True)
        write(script, wrapper(profile))
    for number, command in enumerate(commands):
        try:
            run_hermes(profile, *command)
        except ChangeError as exc:
            done = shown[: number + stale] or ["nothing"]
            raise ChangeError("\n".join([str(exc), "Already done:", *done])) from None
    if not needs_script:
        script.unlink(missing_ok=True)
    return "\n".join(["Done:", *shown, *paused])
