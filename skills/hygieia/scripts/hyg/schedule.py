"""Make native Hermes cron jobs match the skill settings.

The weekly job is a script without a model: no tokens, and no message unless something new
turned up. The monthly job starts an agent with this skill, because research needs judgement.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from .changes import run_hermes
from .home import Profile, read_text

SCRIPT = Path(__file__).resolve().parents[1] / "hygieia.py"
WRAPPER = "hygieia-weekly.py"
MONTHLY_PROMPT = (
    "Use the hygieia skill to do its monthly research review, following references/research.md. "
    "Only report; change nothing. If nothing is worth changing, reply with only [SILENT]."
)
DEFAULTS = {"weekly": "0 9 * * 1", "monthly": "0 10 1 * *", "deliver": "local"}


def settings(profile: Profile) -> dict[str, str]:
    """skills.config.hygieia.*, where an empty schedule turns that job off."""
    configured = profile.get("skills.config.hygieia", {})
    configured = configured if isinstance(configured, dict) else {}
    values = {key: configured.get(key, default) for key, default in DEFAULTS.items()}
    return {key: str(value or "").strip() for key, value in values.items()}


def existing_jobs(profile: Profile) -> dict[str, dict]:
    try:
        jobs = json.loads(read_text(profile.path / "cron" / "jobs.json") or "{}")["jobs"]
        return {job["name"]: job for job in jobs if str(job.get("name")).startswith("hygieia-")}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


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
    extras = {
        "weekly": ["--no-agent", "--script", WRAPPER],
        "monthly": ["--skill", "hygieia"],
    }
    for kind, options in extras.items():
        name, expression = f"hygieia-{kind}", wanted[kind]
        deliver = wanted["deliver"] or DEFAULTS["deliver"]
        job = jobs.get(name)
        if job and not expression:
            commands.append(["cron", "remove", job["id"]])
        elif job:
            schedule = job.get("schedule")
            current = schedule.get("expr") if isinstance(schedule, dict) else schedule
            if (current, job.get("deliver")) != (expression, deliver):
                change = ["--schedule", expression, "--deliver", deliver]
                commands.append(["cron", "edit", job["id"], *change])
        elif expression:
            prompt = [MONTHLY_PROMPT] if kind == "monthly" else []
            flags = ["--name", name, "--deliver", deliver, *options]
            commands.append(["cron", "create", expression, *prompt, *flags])
    return commands


def schedule(profile: Profile, confirm: bool) -> str:
    commands = plan(profile)
    script = profile.path / "scripts" / WRAPPER
    needs_script = bool(settings(profile)["weekly"])
    stale = needs_script and read_text(script) != wrapper(profile)
    if not commands and not stale and needs_script == script.exists():
        return "Scheduled jobs already match the settings."
    shown = [shlex.join(["hermes", "-p", profile.name, *command]) for command in commands]
    if stale:
        shown.insert(0, f"write {script}")
    elif script.exists() and not needs_script:
        shown.append(f"delete {script}")
    if not confirm:
        return "\n".join(["Would run:", *shown])
    if stale:
        script.parent.mkdir(exist_ok=True)
        script.write_text(wrapper(profile), encoding="utf-8")
    for command in commands:
        run_hermes(profile, *command)
    if not needs_script:
        script.unlink(missing_ok=True)
    return "\n".join(["Done:", *shown])
