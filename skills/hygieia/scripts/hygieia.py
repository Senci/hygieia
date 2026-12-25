#!/usr/bin/env python3
"""Hygieia: audit Hermes profiles, and apply or undo reviewed changes.

`audit` only reads; with --new it also remembers what it reported. `dismiss` hides judged findings.
`apply`, `rollback` and `schedule` preview unless given --yes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

if sys.version_info < (3, 11):  # noqa: UP036 - may be run by any interpreter
    sys.exit("Hygieia needs Python 3.11 or newer")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # leave no __pycache__ in the installed skill

from hyg import default_home  # noqa: E402


def hermes_python() -> str | None:
    """Hermes' own Python has ruamel.yaml. The python3 of a normal terminal usually doesn't."""
    home = default_home()
    root = home.parent.parent if home.parent.name == "profiles" else home
    program = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    places = ("installs/*/environments/*/venv", "hermes-agent/.venv", "hermes-agent/venv")
    venvs = [venv for place in places for venv in root.glob(place) if (venv / program).is_file()]
    for venv in sorted(venvs, key=lambda path: path.stat().st_mtime, reverse=True):
        command = [str(venv / program), "-c", "import ruamel.yaml"]
        if subprocess.run(command, capture_output=True).returncode == 0:
            return command[0]
    return None


try:
    import ruamel.yaml  # noqa: F401
except ImportError:
    if not (python := hermes_python()):
        sys.exit("Hygieia needs ruamel.yaml, and no Hermes was found: pip install ruamel.yaml")
    if os.name == "nt":  # execv would return to the prompt too early there
        sys.exit(subprocess.call([python, *sys.argv]))
    os.execv(python, [python, *sys.argv])

from hyg import audit, changes, dismissed, home, schedule  # noqa: E402
from hyg.providers import PROVIDER_CHECKS  # noqa: E402


def count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def render(findings: list[audit.Finding]) -> str:
    """One block per problem, naming the profiles and places that share it once."""
    blocks: dict = {}
    for f in findings:
        block = blocks.setdefault((f.severity, f.check, f.fix), {})
        block.setdefault((f.where, f.message), []).append(f.profile)
    lines = []
    for (severity, check, fix), places in blocks.items():
        rows: dict = {}
        for (where, message), profiles in places.items():
            rows.setdefault((", ".join(profiles), message), []).append(where)
        lines.append(f"{severity.upper():<6} {check}")
        for (profiles, message), found in rows.items():
            lines.append(f"       [{profiles}] {', '.join(found)}: {message}")
        lines.append(f"       -> {fix}")
    return "\n".join(map(audit.safe_line, lines))


def tally(findings: list[audit.Finding], noun: str = "problem") -> str:
    """Counts the blocks that render() prints, not every place one problem shows up in."""
    found = [severity for severity, _ in {(f.severity, f.check) for f in findings}]
    parts = [f"{found.count(name)} {name}" for name in audit.SEVERITIES if name in found]
    return f"{count(len(found), noun)} ({', '.join(parts)})" if found else f"no {noun}s"


def render_overview(rows: list[dict]) -> str:
    lines = ["Profile, route and always-loaded characters (for tool schemas: hermes prompt-size):"]
    for row in rows:
        chars = ", ".join(f"{key} {value:,}" for key, value in row["chars"].items() if value)
        route = f"{row['provider'] or 'auto'} / {row['model'] or 'default'}"
        lines.append(f"  {row['profile']}: {route} (set by {row['model_from']})")
        skills = count(row["skills"], "skill")
        lines.append(f"    {chars or 'no text'}; {skills}; memory: {row['memory_provider']}")
        if row["routes"]:
            lines.append("    " + "; ".join(f"{k}: {v}" for k, v in row["routes"].items()))
    return "\n".join(map(audit.safe_line, lines))


def hermes_version() -> str | None:
    """Release number. Hermes may refresh its own update cache when asked."""
    if not (executable := shutil.which("hermes")):
        return None
    try:
        command = [executable, "--version"]
        output = subprocess.run(command, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"\bv(\d[\w.+-]*)", output)
    return match[1] if match else None


# A chat target such as bot-chat hands the report to an agent, which may otherwise act on it.
REPORT_ONLY = "Report only. Summarize it for the user and change nothing unless they ask."


def report_new(findings: list[audit.Finding], base: Path) -> str:
    """Only what changed since the last --new run. Empty when there is nothing to say."""
    path = base / "hygieia" / "snapshot.json"
    try:
        before = json.loads(path.read_text(encoding="utf-8"))
        known, version = set(before["findings"]), before.get("hermes")
    except (OSError, ValueError, KeyError, TypeError):
        known, version = set(), None
    current = hermes_version() or version
    everything = findings
    hidden = dismissed.load(base)
    findings = [finding for finding in everything if finding.id not in hidden]
    fresh = [finding for finding in findings if finding.id not in known]
    parts = []
    if version and current != version:
        parts.append(
            f"Hermes changed from {version} to {current}. "
            "Ask for the Hygieia upgrade check before relying on scheduled work."
        )
    if fresh:
        older = tally([finding for finding in findings if finding.id in known])
        parts.append(f"Hygieia: {tally(fresh, 'new problem')}. Still open from before: {older}.")
        parts.append(render(fresh))
    snapshot = {"hermes": current, "findings": sorted(finding.id for finding in everything)}
    changes.private_dir(path.parent)
    changes.write(path, json.dumps(snapshot, indent=2) + "\n")
    return "\n\n".join([REPORT_ONLY, *parts]) if parts else ""


def report_since(findings: list[audit.Finding], saved: Path) -> str:
    """What appeared and what went away since a saved `audit --json`."""
    fields = ("severity", "check", "profile", "where", "message", "fix")
    try:
        items = json.loads(saved.read_text(encoding="utf-8-sig"))["findings"]
        before = {item["id"]: audit.Finding(*(item[name] for name in fields)) for item in items}
    except (OSError, ValueError, KeyError, TypeError):
        raise changes.ChangeError(f"{saved} is not a saved audit, made with --json") from None
    fresh = [finding for finding in findings if finding.id not in before]
    now = {finding.id for finding in findings}
    gone = [finding for key, finding in before.items() if key not in now]
    parts = [f"{tally(fresh, 'new problem')}:\n\n{render(fresh)}" if fresh else "Nothing new."]
    if gone:
        parts.append(f"No longer reported:\n\n{render(gone)}")
    return "\n\n".join(parts)


def scope(args, profiles: list[home.Profile]) -> list[home.Profile]:
    """Limit an audit to --profile, and let its sessions start in --cwd."""
    if args.profile:
        unknown = set(args.profile) - {profile.name for profile in profiles}
        if unknown:
            raise changes.ChangeError(f"not in scope: {', '.join(sorted(unknown))}")
        profiles = [profile for profile in profiles if profile.name in args.profile]
    if args.cwd:
        if not args.cwd.is_dir():
            raise changes.ChangeError(f"no such folder: {args.cwd}")
        for profile in profiles:
            profile.working_dir = args.cwd.resolve()
    return profiles


def run_audit(args, active: home.Profile, profiles: list[home.Profile]) -> str:
    if args.new and (args.profile or args.cwd):
        raise changes.ChangeError("--new covers the whole home; use it without --profile or --cwd")
    profiles = scope(args, profiles)
    findings = audit.audit(profiles, PROVIDER_CHECKS)
    if args.new:
        return report_new(findings, active.path)
    if args.since:
        return report_since(findings, args.since)
    rows = [audit.overview(profile) for profile in profiles]
    hidden = dismissed.load(active.path)
    if args.json:
        items = [
            {
                "id": f.id,
                **{k: v for k, v in vars(f).items() if k != "key"},
                "dismissed": hidden[f.id]["reason"] if f.id in hidden else None,
            }
            for f in findings
        ]
        report = {"profiles": rows, "findings": items}
        return audit.mask(json.dumps(report, indent=2, ensure_ascii=False))
    shown = [finding for finding in findings if finding.id not in hidden]
    parts = [render_overview(rows)]
    parts.append(f"{tally(shown)}:\n\n{render(shown)}" if shown else "No findings.")
    if len(shown) < len(findings):
        parts.append(f"Not shown: {len(findings) - len(shown)} dismissed. `dismiss` lists them.")
    return "\n\n".join(parts)


def run_dismiss(args, active: home.Profile, profiles: list[home.Profile]) -> str:
    base = active.path
    if not args.check:
        return dismissed.listing(dismissed.load(base, strict=True))
    if args.undo:
        return dismissed.undo(base, args.check, args.where)
    if not changes.one_line(args.reason):
        raise changes.ChangeError("say why in one line with --reason")
    hidden = dismissed.load(base, strict=True)
    findings = audit.audit(scope(args, profiles), PROVIDER_CHECKS)
    findings = [finding for finding in findings if finding.id not in hidden]
    found = [f for f in findings if f.check == args.check and args.where in f.where]
    if not found:
        names = ", ".join(sorted({finding.check for finding in findings})) or "none"
        raise changes.ChangeError(f"no open finding matches; open checks: {names}")
    return dismissed.add(base, found, args.reason)


def run_apply(args, active: home.Profile, profiles: list[home.Profile]) -> str:
    try:
        source = sys.stdin.buffer.read() if args.plan == "-" else user_path(args.plan).read_bytes()
        plan = json.loads(source.decode("utf-8-sig"))
    except (OSError, ValueError):
        raise changes.ChangeError(f"{args.plan} is not a readable UTF-8 JSON file") from None
    prepared = changes.prepare(profiles, plan)
    if prepared.applied_as:
        return f"Already applied as {prepared.applied_as}. Nothing to do."
    text = changes.preview(prepared)
    if not prepared:
        return f"{text}\nNothing to do."
    if not args.yes:
        return f"{text}\nPreview only. Add --yes."
    change_id = changes.apply(prepared)
    undo = f"To undo it, preview: rollback {change_id}"
    return f"{text}\nApplied as {change_id}. New sessions use it. {undo}"


def run_rollback(args, active: home.Profile, profiles: list[home.Profile]) -> str:
    if args.id:
        return changes.rollback(profiles, args.id, args.yes)
    lines = []
    for _, _, record in reversed(changes.history(profiles)):
        lines.append(f"{record['id']}  {record['status']}  {record['time']}")
        lines += [f"    {c['what']}: {c['reason']}" for c in record["changes"]]
    return "\n".join(lines) or "No recorded changes."


def run_schedule(args, active: home.Profile, profiles: list[home.Profile]) -> str:
    return schedule.schedule(active, args.yes)


def user_path(text: str) -> Path:
    return Path(text).expanduser()


def add_scope(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", action="append", help="limit to this profile (repeatable)")
    parser.add_argument(
        "--cwd", type=user_path, help="as if sessions started in this project folder"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hygieia.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    sub = commands.add_parser("audit", help="report findings; changes nothing")
    add_scope(sub)
    sub.add_argument("--home", type=user_path, help="audit another home, such as a restored backup")
    output = sub.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="machine-readable output")
    output.add_argument("--since", type=user_path, help="compare with a saved --json audit")
    output.add_argument("--new", action="store_true", help="only news since the last --new run")
    sub.set_defaults(run=run_audit)

    sub = commands.add_parser("dismiss", help="stop reporting a judged problem, or list those")
    sub.add_argument("check", nargs="?", help="name of the check, such as skill-long")
    sub.add_argument("--where", default="", help="only places that contain this text")
    add_scope(sub)
    how = sub.add_mutually_exclusive_group()
    how.add_argument("--reason", help="why this is fine; shown in the list")
    how.add_argument("--undo", action="store_true", help="report it again")
    sub.set_defaults(run=run_dismiss)

    sub = commands.add_parser("apply", help="preview or apply a plan file")
    sub.add_argument("plan", help="JSON plan, or - for stdin")
    sub.add_argument("--yes", action="store_true", help="apply after a backup")
    sub.set_defaults(run=run_apply)

    sub = commands.add_parser("rollback", help="list changes, or undo one")
    sub.add_argument("id", nargs="?")
    sub.add_argument("--yes", action="store_true", help="restore")
    sub.set_defaults(run=run_rollback)

    sub = commands.add_parser("schedule", help="match cron jobs to skills.config.hygieia.*")
    sub.add_argument("--yes", action="store_true", help="create, edit or remove jobs")
    sub.set_defaults(run=run_schedule)

    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    base = (getattr(args, "home", None) or default_home()).expanduser()
    if not base.is_dir():
        print(f"No Hermes home at {base}", file=sys.stderr)
        return 2
    try:
        active, profiles = home.discover(base)
        text = args.run(args, active, profiles)
    except (changes.ChangeError, OSError) as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 1
    try:
        if text:
            print(text, flush=True)
    except BrokenPipeError:  # the reader, such as `head`, has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    for name in ("SIGTERM", "SIGHUP"):  # let a timeout or closed terminal undo, like Ctrl+C
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda number, _: sys.exit(128 + number))
    sys.exit(main())
