"""Apply a reviewed plan to one profile, and undo it.

Every file a change touches is backed up first and restored as a whole. Config settings are
written by `hermes config`, which owns that file's format. Afterwards the file must differ in the
requested setting only, or everything is put back. Skills are out of scope: `skill_manage` and
`hermes curator` already have locks, a ledger and rollback for them.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from .audit import MEMORY_LIMITS
from .home import ENTRY_DELIMITER, MEMORY, SOUL, USER, Profile, leaves, lookup, parse_yaml

CONFIG = "config.yaml"
EDITABLE = (SOUL, MEMORY, USER)
# Settings that only trade cost, speed and context. Anything that grants access, runs code, names
# an endpoint or picks the main model is left to the user, so new Hermes settings start out refused.
TUNABLE = (
    "agent.max_turns",
    "agent.reasoning_effort",
    "auxiliary.*.model",
    "auxiliary.*.provider",
    "auxiliary.*.reasoning_effort",
    "auxiliary.*.timeout",
    "compression.*",
    "context_file_max_chars",
    "credential_pool_strategies.*",
    "cron.model",
    "curator.*",
    "delegation.max_iterations",
    "delegation.model",
    "delegation.provider",
    "delegation.reasoning_effort",
    "memory.memory_char_limit",
    "memory.memory_enabled",
    "memory.nudge_interval",
    "memory.user_char_limit",
    "memory.user_profile_enabled",
    "prompt_caching.*",
    "skills.disabled",
    "skills.index_desc_limit",
    "tool_output.*",
    "tools.tool_search.*",
)


class ChangeError(Exception):
    """A plan or rollback that cannot be carried out safely."""


@dataclass
class Prepared:
    profile: Profile
    plan: str  # identity of the plan, without its reasons
    summary: list[dict]  # what and why, for the change list
    config: list[tuple[str, Any, Any]] = field(default_factory=list)  # key, old, new
    files: dict[str, tuple[str, str]] = field(default_factory=dict)  # label -> old, new
    skipped: list[str] = field(default_factory=list)
    applied_as: str | None = None

    def __bool__(self) -> bool:
        return not self.applied_as and bool(self.config or self.files)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load(path: Path) -> str:
    """Exact text, keeping line endings, so a restore is byte-identical."""
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ChangeError(f"{path.name}: is not valid UTF-8") from None


def target(profile: Profile, label: str) -> Path:
    path = profile.path / label
    if not path.is_file():
        raise ChangeError(f"{label}: no such file in profile {profile.name}")
    if path.resolve() != profile.path.resolve() / label:
        raise ChangeError(f"{label}: is a symlink; edit the file it points to yourself")
    return path


def prepare(profiles: list[Profile], plan: Any) -> Prepared:
    """Validate a plan against the current files. Writes nothing."""
    if not isinstance(plan, dict) or not isinstance(plan.get("changes"), list):
        raise ChangeError('a plan is {"profile": NAME, "changes": [...]}')
    profile = next((p for p in profiles if p.name == plan.get("profile")), None)
    if profile is None:
        names = ", ".join(p.name for p in profiles)
        raise ChangeError(f"profile {plan.get('profile')!r} is not in scope (have: {names})")
    steps, summary = [], []
    for number, change in enumerate(plan["changes"], 1):
        keys = set(change) if isinstance(change, dict) else set()
        kind = "file" if "file" in keys else "config"
        if keys != {kind, "old", "new", "reason"} or not isinstance(change[kind], str):
            raise ChangeError(f"change {number}: needs file or config, and old, new and reason")
        steps.append([kind, change[kind], change["old"], change["new"]])
        summary.append({"what": change[kind], "reason": str(change["reason"])})
    prepared = Prepared(profile, digest(json.dumps(steps, sort_keys=True)), summary)
    for _, _, record in history([profile]):
        same = (record["status"], record.get("plan")) == ("applied", prepared.plan)
        if same and not drift(profile, record):
            prepared.applied_as = record["id"]
            return prepared
    for number, (kind, name, old, new) in enumerate(steps, 1):
        try:
            (prepare_edit if kind == "file" else prepare_config)(prepared, name, old, new)
        except ChangeError as exc:
            raise ChangeError(f"change {number}: {exc}") from None
    for label, (old, new) in prepared.files.items():
        if label in MEMORY_LIMITS:
            entries = [entry.strip() for entry in new.split(ENTRY_DELIMITER)]
            new = ENTRY_DELIMITER.join(entry for entry in entries if entry)
            prepared.files[label] = old, new
            limit = profile.limit(*MEMORY_LIMITS[label])
            if len(new) > max(limit, len(old)):
                raise ChangeError(f"{label}: {len(new)} characters exceed the limit of {limit}")
    return prepared


def prepare_edit(prepared: Prepared, label: str, old: Any, new: Any) -> None:
    if label not in EDITABLE:
        raise ChangeError(f"{label}: only {', '.join(EDITABLE)} can be edited")
    if not isinstance(old, str) or not isinstance(new, str) or not old:
        raise ChangeError("old and new must be text, and old must not be empty")
    try:
        new.encode()
    except UnicodeEncodeError:
        raise ChangeError("new contains characters that cannot be saved") from None
    path = target(prepared.profile, label)
    original, text = prepared.files.get(label) or (load(path),) * 2
    if (found := text.count(old)) != 1:
        problem = "was not found" if not found else f"occurs {found} times; include more context"
        raise ChangeError(f"{label}: the text to replace {problem}")
    prepared.files[label] = original, text.replace(old, new)


def prepare_config(prepared: Prepared, key: str, old: Any, new: Any) -> None:
    profile = prepared.profile
    same_depth = (pattern for pattern in TUNABLE if pattern.count(".") == key.count("."))
    if not any(fnmatchcase(key, pattern) for pattern in same_depth):
        raise ChangeError(f"{key}: is not a setting Hygieia tunes; the user can set it themselves")
    items = new if isinstance(new, list) else [new]
    if new is not None and not all(isinstance(item, (str, int, float)) for item in items):
        raise ChangeError(f"{key}: new must be a number, true, false, text, a list, or null")
    target(profile, CONFIG)
    if profile.config_error:
        raise ChangeError(f"{CONFIG}: {profile.config_error}")
    if profile.origin(key) == "managed":
        raise ChangeError(f"{key}: is pinned by managed scope")
    if any(key == other for other, _, _ in prepared.config):
        raise ChangeError(f"{key}: is listed twice")
    current = lookup(profile.user_config, key)
    if current == new:
        prepared.skipped.append(f"{key}: already set")
    elif current != old:
        raise ChangeError(f"{key}: is {show(current)} now, but the plan expects {show(old)}")
    else:
        prepared.config.append((key, old, new))


def show(value: Any) -> str:
    if value is None:
        return "not set"
    return "a section" if isinstance(value, dict) else json.dumps(value, ensure_ascii=False)


def preview(prepared: Prepared) -> str:
    lines = [f"Profile {prepared.profile.name}"]
    lines += [f"config {key}: {show(old)} -> {show(new)}" for key, old, new in prepared.config]
    for label, (old, new) in prepared.files.items():
        before, after = old.splitlines(), new.splitlines()
        lines += difflib.unified_diff(before, after, label, label, lineterm="", n=1)
    return "\n".join(lines + [f"skip   {item}" for item in prepared.skipped])


def run_hermes(profile: Profile, *args: str) -> str:
    """Run the native CLI for one profile and return its standard output."""
    executable = shutil.which("hermes")
    if not executable:
        raise ChangeError("the hermes command is not on PATH")
    command = [executable, "-p", profile.name, *args]
    try:
        result = subprocess.run(
            command, capture_output=True, encoding="utf-8", errors="replace", timeout=180
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ChangeError(f"hermes {args[0]} {args[1]} failed: {type(exc).__name__}") from None
    if result.returncode:
        detail = (result.stdout + result.stderr).strip()[-300:]
        raise ChangeError(f"hermes {args[0]} {args[1]} failed: {detail}")
    return result.stdout


def confirm_native_target(profile: Profile) -> None:
    """Make sure `hermes -p NAME` means this directory before letting it write."""
    lines = run_hermes(profile, "config", "path").strip().splitlines()
    try:
        same = os.path.samefile(Path(lines[-1].strip()).parent, profile.path)
    except (IndexError, OSError):
        same = False
    if not same:
        raise ChangeError(f"hermes resolves profile {profile.name} to another directory")


def settings(text: str) -> dict[str, Any]:
    """Every value in a config file by dotted key. Empty sections do not count."""
    data = parse_yaml(text)
    found = leaves(data) if isinstance(data, dict) else ()
    return {key: value for key, value in found if value is not None and value != {}}


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the lock Hermes' memory tool uses, so a live session cannot write in between."""
    if path.parent.name != "memories":
        yield
        return
    with open(path.with_name(path.name + ".lock"), "a+", encoding="utf-8") as handle:
        try:
            import fcntl
        except ImportError:
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield


def write(path: Path, text: str, mode: int = 0o600) -> None:
    """Replace a file in one step, so that a crash leaves the old or the new version."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(text.encode())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def replace(path: Path, text: str, expected: str) -> None:
    """Write `text`, but only over the content that was reviewed."""
    with locked(path):
        if digest(load(path)) != expected:
            raise ChangeError(f"{path.name}: changed in the meantime")
        write(path, text, path.stat().st_mode & 0o777)


def backup(folder: Path, label: str) -> Path:
    return folder / label.replace("/", "_")


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def save(folder: Path, record: dict) -> None:
    write(folder / "change.json", json.dumps(record, indent=2, ensure_ascii=False) + "\n")


def apply(prepared: Prepared) -> str:
    """Back up, change, verify. Any failure restores what was already changed."""
    profile, now = prepared.profile, datetime.now(UTC)
    if prepared.config:
        confirm_native_target(profile)
    before = {label: old for label, (old, _) in prepared.files.items()}
    if prepared.config:
        before[CONFIG] = load(target(profile, CONFIG))
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    folder = private_dir(private_dir(profile.path / "hygieia") / "changes") / stamp
    private_dir(folder)
    for label, text in before.items():
        write(backup(folder, label), text)
    record = {
        "id": f"{profile.name}-{stamp}",
        "time": now.astimezone().isoformat(timespec="seconds"),
        "status": "applying",
        "plan": prepared.plan,
        "changes": prepared.summary,
        "files": {label: {"before": digest(text)} for label, text in before.items()},
    }
    save(folder, record)

    def written(label: str) -> None:
        record["files"][label]["after"] = digest(load(profile.path / label))
        save(folder, record)

    try:
        for key, _, new in prepared.config:
            set_config(profile, key, new, lambda: written(CONFIG))
        for label, (old, new) in prepared.files.items():
            replace(target(profile, label), new, digest(old))
            written(label)
    except BaseException as exc:
        problems = restore(profile, folder, record)
        record["status"] = "failed" if problems else "undone"
        save(folder, record)
        if not isinstance(exc, Exception):  # Ctrl+C
            raise
        outcome = "This plan changed nothing"
        if problems:
            outcome = f"Could not undo {', '.join(problems)}; originals: {folder}"
        raise ChangeError(f"{exc}. {outcome}") from None
    record["status"] = "applied"
    save(folder, record)
    return record["id"]


def set_config(profile: Profile, key: str, new: Any, written: Callable[[], None]) -> None:
    """Change one setting through Hermes, then confirm that nothing else changed with it."""
    path = target(profile, CONFIG)
    expected = settings(load(path))
    expected.pop(key, None)
    if new is not None:
        expected[key] = new
    text = new if isinstance(new, str) else json.dumps(new, ensure_ascii=False)
    try:
        run_hermes(profile, "config", *(["unset", key] if new is None else ["set", key, text]))
    finally:
        written()
    stored = settings(load(path))
    differing = [k for k in {*stored, *expected} if stored.get(k) != expected.get(k)]
    if differing:
        raise ChangeError(f"{key}: Hermes stored something else in {', '.join(sorted(differing))}")


def restore(profile: Profile, folder: Path, record: dict) -> list[str]:
    """Put back each file that this change wrote. Returns those that could not be."""
    problems = []
    for label, state in record["files"].items():
        if state.get("after") in (None, state["before"]):
            continue
        try:
            path = target(profile, label)
            if digest(load(path)) != state["before"]:
                replace(path, load(backup(folder, label)), state["after"])
        except (OSError, ChangeError):
            problems.append(label)
    return problems


def history(profiles: list[Profile]) -> list[tuple[Profile, Path, dict]]:
    """Recorded changes, oldest first. A damaged record is listed but cannot be used."""
    found = []
    for profile in profiles:
        for path in sorted((profile.path / "hygieia" / "changes").glob("*/")):
            try:
                record = json.loads((path / "change.json").read_text(encoding="utf-8"))
                usable = all(state["before"] for state in record["files"].values())
                usable = usable and all(c["what"] and "reason" in c for c in record["changes"])
                usable = usable and {"id", "status", "time"} <= set(record)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                usable = False
            if not usable:
                record = {"id": f"{profile.name}-{path.name}", "status": "damaged"}
                record |= {"time": "", "changes": [], "files": {}}
            found.append((profile, path, record))
    return found


def drift(profile: Profile, record: dict) -> list[str]:
    """Files edited after the change was applied. Rolling back would lose those edits."""
    changed = []
    for label, state in record["files"].items():
        try:
            current = digest(load(target(profile, label)))
        except (OSError, ChangeError):
            current = "unreadable"
        if current not in (state["before"], state.get("after")):
            changed.append(label)
    return changed


def rollback(profiles: list[Profile], change_id: str, confirm: bool) -> str:
    match = next((entry for entry in history(profiles) if entry[2]["id"] == change_id), None)
    if match is None:
        raise ChangeError(f"no change {change_id!r} in scope")
    profile, folder, record = match
    if record["status"] in ("undone", "rolled back"):
        return f"{change_id} is already {record['status']}."
    if record["status"] == "damaged":
        raise ChangeError(f"the record is damaged; originals: {folder}")
    if changed := drift(profile, record):
        raise ChangeError(
            f"{', '.join(changed)} was edited since. Undo newer changes first, or make a new plan "
            f"that restores only the affected text. Originals: {folder}"
        )
    names = ", ".join(record["files"])
    if not confirm:
        return f"Would restore in profile {profile.name}: {names}\nPreview only. Add --yes."
    if problems := restore(profile, folder, record):
        raise ChangeError(f"could not restore {', '.join(problems)}; originals: {folder}")
    record["status"] = "rolled back"
    save(folder, record)
    return f"Restored in profile {profile.name}: {names}"
