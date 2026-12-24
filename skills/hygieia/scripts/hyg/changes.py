"""Apply a reviewed plan to one profile, and undo it.

Text files are edited in place with a backup. Config keys go through `hermes config`, which
owns validation and formatting of config.yaml. Skills are out of scope: `skill_manage` and
`hermes curator` already have locks, a ledger and rollback for them.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .audit import MEMORY_LIMITS, SECRET_KEY
from .home import ENTRY_DELIMITER, MEMORY, SOUL, USER, Profile, lookup

EDITABLE = (SOUL, MEMORY, USER)
# Settings that grant access or run code. Changing them is never an optimization.
PROTECTED = {"approvals", "auth", "command_allowlist", "hooks", "hooks_auto_accept"}
PROTECTED |= {"mcp_servers", "plugins", "secrets", "security"}
MISSING = object()


class ChangeError(Exception):
    """A plan or rollback that cannot be carried out safely. Nothing is left half-changed."""


@dataclass
class Prepared:
    profile: Profile
    config: list[dict] = field(default_factory=list)  # {key, had, old, value, unset}
    files: dict[str, tuple[str, str]] = field(default_factory=dict)  # label -> (old, new)
    skipped: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.config or self.files)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load(path: Path) -> str:
    """Exact text, keeping line endings, so a restore is byte-identical."""
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ChangeError(f"{path.name}: is not valid UTF-8") from None


def edit(text: str, old: str, new: str) -> str:
    """Replace the single occurrence of `old`. Returns `text` unchanged if already done."""
    found = text.count(old)
    if new and new in text and found == text.count(new) * new.count(old):
        return text
    if not found:
        if new:
            raise ChangeError("the text to replace was not found")
        return text
    if found > 1:
        raise ChangeError(f"the text to replace occurs {found} times; include more context")
    return text.replace(old, new)


def target(profile: Profile, label: str) -> Path:
    if label not in EDITABLE:
        raise ChangeError(f"{label}: only {', '.join(EDITABLE)} can be edited")
    path = profile.path / label
    if not path.is_file():
        raise ChangeError(f"{label}: no such file in profile {profile.name}")
    if path.resolve() != profile.path.resolve() / label:
        raise ChangeError(f"{label}: is a symlink; edit the file it points to yourself")
    return path


def prepare(profiles: list[Profile], plan: Any) -> Prepared:
    """Validate a plan against current files. Writes nothing."""
    if not isinstance(plan, dict) or not isinstance(plan.get("changes"), list):
        raise ChangeError('a plan is {"profile": NAME, "changes": [...]}')
    profile = next((p for p in profiles if p.name == plan.get("profile")), None)
    if profile is None:
        names = ", ".join(p.name for p in profiles)
        raise ChangeError(f"profile {plan.get('profile')!r} is not in scope (have: {names})")
    prepared = Prepared(profile)
    for number, change in enumerate(plan["changes"], 1):
        try:
            keys = set(change) - {"reason"} if isinstance(change, dict) else set()
            if keys == {"file", "old", "new"}:
                prepare_edit(prepared, change)
            elif keys in ({"config", "value"}, {"config", "unset"}):
                prepare_config(prepared, change)
            else:
                raise ChangeError("needs file, old and new, or config with value or unset")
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


def prepare_edit(prepared: Prepared, change: dict) -> None:
    label, old, new = change["file"], change["old"], change["new"]
    if not all(isinstance(value, str) for value in (label, old, new)) or not old:
        raise ChangeError("file, old and new must be strings, and old must not be empty")
    path = target(prepared.profile, label)
    original, text = prepared.files.get(label) or (load(path),) * 2
    if (result := edit(text, old, new)) == text:
        prepared.skipped.append(f"{label}: already done")
    else:
        prepared.files[label] = original, result


def prepare_config(prepared: Prepared, change: dict) -> None:
    profile, key, unset = prepared.profile, change["config"], "unset" in change
    value = change.get("value")
    if not isinstance(key, str) or not re.fullmatch(r"[a-z][\w-]*(\.[\w-]+)*", key):
        raise ChangeError("config must be a dotted config.yaml key")
    if key.split(".")[0] in PROTECTED or SECRET_KEY.search(key):
        raise ChangeError(f"{key}: security settings and credentials are yours to change")
    if any(key == item["key"] for item in prepared.config):
        raise ChangeError(f"{key}: listed twice")
    if unset and change["unset"] is not True:
        raise ChangeError("unset must be true")
    if not unset and not storable(value):
        raise ChangeError(f"{key}: value must be a number, true, false, text or a list of those")
    if profile.config_error:
        raise ChangeError(f"config.yaml: {profile.config_error}")
    if profile.origin(key) == "managed":
        raise ChangeError(f"{key}: pinned by managed scope")
    old = lookup(profile.user_config, key, MISSING)
    if isinstance(old, dict):
        raise ChangeError(f"{key}: is a section; name a single setting")
    if old is not MISSING and not storable(old):
        raise ChangeError(f"{key}: its current value could not be restored later")
    if (old is MISSING) if unset else (type(old) is type(value) and old == value):
        prepared.skipped.append(f"{key}: already done")
        return
    had = old is not MISSING
    prepared.config.append(
        {"key": key, "had": had, "old": old if had else None, "value": value, "unset": unset}
    )


def storable(value: Any) -> bool:
    """Whether `hermes config set` can write the value back exactly."""
    if isinstance(value, list):
        return all(isinstance(item, (str, int, float)) for item in value)
    if isinstance(value, str):
        # Hermes parses these as null, booleans, numbers or options rather than text.
        return bool(value) and not value.startswith("-") and not reads_as_other(value)
    return isinstance(value, (bool, int, float))


def reads_as_other(value: str) -> bool:
    if value.strip().lower() in {"none", "null", "~", "true", "false", "yes", "no", "on", "off"}:
        return True
    try:
        float(value)
    except ValueError:
        return value.lstrip()[:1] in ("[", "{")
    return True


def preview(prepared: Prepared) -> str:
    lines = [f"Profile {prepared.profile.name}"]
    for item in prepared.config:
        old = json.dumps(item["old"]) if item["had"] else "(default)"
        new = "(default)" if item["unset"] else json.dumps(item["value"])
        lines.append(f"config {item['key']}: {old} -> {new}")
    for label, (old, new) in prepared.files.items():
        diff = difflib.unified_diff(
            old.splitlines(), new.splitlines(), label, label, lineterm="", n=1
        )
        lines += diff
    return "\n".join(lines + [f"skip   {item}" for item in prepared.skipped])


def run_hermes(profile: Profile, *args: str) -> str:
    """Run the native CLI for one profile and return its output."""
    executable = shutil.which("hermes")
    if not executable:
        raise ChangeError("the hermes command is not on PATH")
    try:
        result = subprocess.run(
            [executable, "-p", profile.name, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ChangeError(f"hermes {args[0]} {args[1]} failed: {type(exc).__name__}") from None
    output = (result.stdout + result.stderr).strip()
    if result.returncode:
        raise ChangeError(f"hermes {args[0]} {args[1]} failed: {output[-300:]}")
    return output


def write_config(profile: Profile, key: str, value: Any, unset: bool) -> None:
    """Set or unset one key, then confirm what Hermes actually stored."""
    if unset:
        run_hermes(profile, "config", "unset", key)
    else:
        text = value if isinstance(value, str) else json.dumps(value)
        run_hermes(profile, "config", "set", key, text)
    stored = lookup(Profile(profile.name, profile.path).user_config, key, MISSING)
    if (stored is not MISSING) if unset else (stored != value):
        raise ChangeError(f"{key}: Hermes did not store the requested value")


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


def replace(path: Path, text: str, expected: str) -> None:
    """Atomically write `text`, but only over the content that was reviewed."""
    with locked(path):
        if digest(load(path)) != expected:
            raise ChangeError(f"{path.name}: changed in the meantime; nothing written")
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(text.encode())
            shutil.copymode(path, temporary)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def write_private(path: Path, text: str) -> None:
    path.write_bytes(text.encode())
    path.chmod(0o600)


def save(folder: Path, record: dict) -> None:
    write_private(folder / "change.json", json.dumps(record, indent=2) + "\n")


def apply(prepared: Prepared) -> str:
    """Back up, change, verify. Any failure restores what was already changed."""
    profile = prepared.profile
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    folder = private_dir(private_dir(profile.path / "hygieia") / "changes") / stamp
    private_dir(folder)
    record = {"id": f"{profile.name}-{stamp}", "status": "applying", "config": [], "files": []}
    for index, (label, (old, new)) in enumerate(prepared.files.items()):
        write_private(folder / f"{index}.before", old)
        record["files"].append({"file": label, "before": digest(old), "after": digest(new)})
    save(folder, record)
    try:
        for item in prepared.config:
            record["config"].append(item)
            save(folder, record)
            write_config(profile, item["key"], item["value"], item["unset"])
        for label, (old, new) in prepared.files.items():
            replace(target(profile, label), new, digest(old))
    except BaseException as exc:
        problems = restore(profile, folder, record)
        record["status"] = "failed" if problems else "undone"
        save(folder, record)
        detail = f"; restore by hand from {folder}: {', '.join(problems)}" if problems else ""
        if isinstance(exc, ChangeError):
            raise ChangeError(f"{exc}. Earlier steps were undone{detail}") from None
        raise
    record["status"] = "applied"
    save(folder, record)
    return record["id"]


def restore(profile: Profile, folder: Path, record: dict) -> list[str]:
    """Put back everything in `record` that is still as applied. Returns what could not be."""
    problems = []
    for index, item in enumerate(record["files"]):
        path = profile.path / item["file"]
        try:
            if digest(load(path)) != item["before"]:
                replace(path, load(folder / f"{index}.before"), item["after"])
        except (OSError, ChangeError):
            problems.append(item["file"])
    for item in reversed(record["config"]):
        try:
            current = lookup(Profile(profile.name, profile.path).user_config, item["key"], MISSING)
            if (current != item["old"]) if item["had"] else (current is not MISSING):
                write_config(profile, item["key"], item["old"], unset=not item["had"])
        except ChangeError:
            problems.append(item["key"])
    return problems


def history(profiles: list[Profile]) -> list[tuple[Profile, Path, dict]]:
    found = []
    for profile in profiles:
        for path in sorted((profile.path / "hygieia" / "changes").glob("*/change.json")):
            try:
                found.append((profile, path.parent, json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
    return found


def drift(profile: Profile, record: dict) -> list[str]:
    """Items edited after the change was applied. Rolling back would lose those edits."""
    changed = []
    for item in record["files"]:
        path = profile.path / item["file"]
        if not path.is_file() or digest(load(path)) not in (item["after"], item["before"]):
            changed.append(item["file"])
    for item in record["config"]:
        current = lookup(profile.user_config, item["key"], MISSING)
        applied = (current is MISSING) if item["unset"] else (current == item["value"])
        original = (current == item["old"]) if item["had"] else (current is MISSING)
        if not applied and not original:
            changed.append(item["key"])
    return changed


def rollback(profiles: list[Profile], change_id: str, confirm: bool) -> str:
    match = next((entry for entry in history(profiles) if entry[2]["id"] == change_id), None)
    if match is None:
        raise ChangeError(f"no change {change_id!r} in scope")
    profile, folder, record = match
    if record["status"] in ("undone", "rolled back"):
        return f"{change_id} is already {record['status']}"
    if changed := drift(profile, record):
        raise ChangeError(
            f"edited since: {', '.join(changed)}. Rolling back would lose that; originals: {folder}"
        )
    items = [item["file"] for item in record["files"]] + [item["key"] for item in record["config"]]
    if not confirm:
        return f"Would restore in profile {profile.name}: {', '.join(items)}"
    if problems := restore(profile, folder, record):
        raise ChangeError(f"could not restore {', '.join(problems)}; originals: {folder}")
    record["status"] = "rolled back"
    save(folder, record)
    return f"Restored in profile {profile.name}: {', '.join(items)}"
