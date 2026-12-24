"""Find Hermes profiles and read their files. Nothing in this module writes."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

SOUL = "SOUL.md"
MEMORY = "memories/MEMORY.md"
USER = "memories/USER.md"
ENTRY_DELIMITER = "\n§\n"

# Files that make a directory under profiles/ a real profile (Hermes' own rule).
IDENTITY_FILES = ("config.yaml", ".env", SOUL, "profile.yaml", "auth.json", "state.db")
CONTEXT_FILES = ("AGENTS.override.md", "AGENTS.md", "CLAUDE.md", ".cursorrules")
SKIPPED_DIRS = {"node_modules", "site-packages", "venv", "__pycache__"}
SKILL_SUPPORT_DIRS = {"references", "templates", "assets", "scripts"}
CONFIG_PROMPTS = ("agent.system_prompt", "agent.environment_hint", "agent.coding_instructions")
FALSY = {"", "0", "false", "no", "off"}
THIS_PLATFORM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def default_home() -> Path:
    if value := os.environ.get("HERMES_HOME", "").strip():
        return Path(value).expanduser()
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "hermes"
    return Path.home() / ".hermes"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def merge(base: dict, override: dict) -> dict:
    """Leaf-level merge with Hermes' semantics: an empty section never erases a mapping."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(result.get(key), dict):
            if isinstance(value, dict):
                result[key] = merge(result[key], value)
            elif value is not None:
                result[key] = value
        else:
            result[key] = value
    return result


def lookup(config: dict, dotted: str, default: Any = None) -> Any:
    node: Any = config
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def leaves(node: dict | list, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """(dotted key, value) pairs. Lists of mappings are walked by index."""
    for key, value in node.items() if isinstance(node, dict) else enumerate(node):
        dotted = f"{prefix}{key}"
        nested = isinstance(value, dict) or (
            isinstance(value, list) and any(isinstance(item, dict) for item in value)
        )
        if nested and value:
            yield from leaves(value, f"{dotted}.")
        else:
            yield dotted, value


def parse_yaml(text: str) -> Any:
    """Parse the way Hermes does: YAML 1.1, fast parser first, pure Python for what it rejects."""

    def load(pure: bool) -> Any:
        parser = YAML(typ="safe", pure=pure)
        parser.version = (1, 1)
        return parser.load(text)

    try:
        return load(pure=False)
    except YAMLError:
        return load(pure=True)


def load_yaml(path: Path) -> tuple[dict, str | None]:
    """Return (mapping, error). A missing file is an empty mapping, not an error."""
    try:
        data = parse_yaml(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}, None
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        return {}, f"invalid YAML{f' at line {mark.line + 1}' if mark else ''}"
    except (OSError, ValueError, RecursionError) as exc:  # ValueError: bad UTF-8, impossible date
        return {}, f"unreadable ({type(exc).__name__})"
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return {}, "top level is not a mapping"
    try:
        json.dumps(data, default=str, skipkeys=True)
    except (ValueError, RecursionError):
        return {}, "contains a reference to itself"
    if isinstance(data.get("model"), str):  # shorthand for model.default
        data["model"] = {"default": data["model"]}
    return data, None


def env_flags(path: Path) -> dict[str, bool]:
    """Variable names mapped to "has a truthy value". Values are never kept."""
    names = {}
    for line in read_text(path).splitlines():
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$", line)
        if match:
            names[match[1]] = match[2].strip("'\"").lower() not in FALSY
    return names


def strings(value: Any) -> list[str]:
    """A list setting, tolerating a single string and ignoring anything else."""
    values = value if isinstance(value, list) else [value]
    return [item for item in values if isinstance(item, str) and item]


def managed_dir() -> Path | None:
    value = os.environ.get("HERMES_MANAGED_DIR", "").strip()
    if not value and sys.platform == "win32":
        return None
    path = Path(value or "/etc/hermes")
    return path if path.is_dir() else None


@dataclass(frozen=True)
class Source:
    """One text that goes into the prompt: a file, a config value or a job's prompt."""

    label: str
    path: Path
    text: str

    def units(self) -> list[tuple[int, str]]:
        """(line, text) of each statement: a memory entry, bullet or paragraph."""
        if self.label in (MEMORY, USER):
            units, line = [], 1
            for entry in self.text.split(ENTRY_DELIMITER):
                if entry.strip():
                    units.append((line, entry.strip()))
                line += entry.count("\n") + 2
            return units
        units, current, start, fenced, commented = [], [], 0, False, False
        for number, raw in enumerate([*self.text.splitlines(), ""], 1):
            text = raw.strip()
            comment = not fenced and (commented or text.startswith("<!--"))
            commented = comment and "-->" not in text
            fence = not comment and text.startswith(("```", "~~~"))
            starts_item = re.match(r"([-*+]|\d+[.)])\s+", text)
            if current and (not text or comment or fence or starts_item or text.startswith("#")):
                units.append((start, " ".join(current)))
                current = []
            if fence:
                fenced = not fenced
            elif text and not (fenced or comment or text.startswith(("#", "|"))):
                if not current:
                    start = number
                current.append(text[starts_item.end() :] if starts_item else text)
        return units


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path  # the SKILL.md
    tier: int  # 0 = profile, 1 = skills.create_dir, 2+ = skills.external_dirs
    owner: str  # user | bundled | hub | external | system
    error: str | None
    body: str


class Profile:
    """A read-only view of one profile home."""

    def __init__(self, name: str, path: Path):
        self.name = name
        self.path = path

    @cached_property
    def _loaded(self) -> tuple[dict, str | None]:
        return load_yaml(self.path / "config.yaml")

    @property
    def user_config(self) -> dict:
        return self._loaded[0]

    @property
    def config_error(self) -> str | None:
        return self._loaded[1]

    @cached_property
    def managed_config(self) -> dict:
        directory = managed_dir()
        return load_yaml(directory / "config.yaml")[0] if directory else {}

    @cached_property
    def config(self) -> dict:
        """Explicit settings after precedence: managed over user. Defaults are not included."""
        return merge(self.user_config, self.managed_config)

    def get(self, dotted: str, default: Any = None) -> Any:
        value = lookup(self.config, dotted)
        return default if value is None else value

    def limit(self, dotted: str, default: int) -> int:
        value = self.get(dotted, default)
        return value if type(value) is int and value > 0 else default

    def origin(self, dotted: str) -> str:
        missing = object()
        if lookup(self.managed_config, dotted, missing) is not missing:
            return "managed"
        return "default" if lookup(self.user_config, dotted, missing) is missing else "user"

    @cached_property
    def _env_files(self) -> dict[str, bool]:
        directory = managed_dir()
        managed = env_flags(directory / ".env") if directory else {}
        return env_flags(self.path / ".env") | managed

    def variable(self, name: str) -> bool | None:
        """None if unset, else whether it is truthy. Managed .env wins, the shell comes last."""
        if name in self._env_files:
            return self._env_files[name]
        value = os.environ.get(name)
        return None if value is None else value.strip().lower() not in FALSY

    @cached_property
    def working_dir(self) -> Path | None:
        cwd = self.get("terminal.cwd")
        path = Path(os.path.expanduser(cwd)) if isinstance(cwd, str) else None
        local = self.get("terminal.backend", "local") == "local"
        return path if local and path and path.is_absolute() else None

    @cached_property
    def context(self) -> tuple[list[Path], list[Path]]:
        """(loaded, ignored) project context files for terminal.cwd. The first type wins."""
        cwd = self.working_dir
        if not cwd or not os.path.isdir(cwd):
            return [], []
        chain = [cwd, *cwd.parents]
        root = next((i for i, folder in enumerate(chain) if (folder / ".git").exists()), 0)
        chain = chain[: root + 1]
        hermes = [f / n for f in chain for n in (".hermes.md", "HERMES.md") if (f / n).is_file()]
        groups = [hermes[:1]]
        # AGENTS.md merges from the git root down, and an override replaces its sibling.
        agents = [
            next((f / n for n in CONTEXT_FILES[:2] if (f / n).is_file()), None)
            for f in reversed(chain)
        ]
        groups.append([path for path in agents if path])
        groups.append([cwd / n for n in CONTEXT_FILES[2:3] if (cwd / n).is_file()])
        cursor = [cwd / n for n in CONTEXT_FILES[3:] if (cwd / n).is_file()]
        groups.append(cursor + sorted((cwd / ".cursor" / "rules").glob("*.mdc")))
        groups = [group for group in groups if group]
        return (groups[0], [path for group in groups[1:] for path in group]) if groups else ([], [])

    @cached_property
    def sources(self) -> list[Source]:
        enabled = [SOUL]
        if self.get("memory.memory_enabled", True):
            enabled.append(MEMORY)
        if self.get("memory.user_profile_enabled", True):
            enabled.append(USER)
        files = [(label, self.path / label) for label in enabled]
        files += [(str(path), path) for path in self.context[0]]
        found = [Source(label, path, text) for label, path in files if (text := read_text(path))]
        path = self.path / "config.yaml"
        texts = ((key, "\n".join(strings(self.get(key)))) for key in CONFIG_PROMPTS)
        return found + [Source(f"{path.name}: {key}", path, text) for key, text in texts if text]

    @cached_property
    def jobs(self) -> list[dict] | None:
        """All cron jobs, or None if the file cannot be read."""
        path = self.path / "cron" / "jobs.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            jobs = data.get("jobs", []) if isinstance(data, dict) else data
            if isinstance(jobs, dict):  # Hermes also accepts a mapping by ID
                jobs = [{"id": key, **job} for key, job in jobs.items() if isinstance(job, dict)]
            return [job for job in jobs if isinstance(job, dict) and job.get("id")]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError):
            return None

    @cached_property
    def routes(self) -> list[tuple[str, str, str]]:
        """(config key or job, provider, model) for every model slot this profile sets."""

        def add(key: str, node: Any, provider: str = "provider", model: str = "model") -> None:
            if isinstance(node, dict) and (node.get(provider) or node.get(model)):
                found.append((key, str(node.get(provider) or ""), str(node.get(model) or "")))

        found: list[tuple[str, str, str]] = []
        add("model", self.get("model"), model="default")
        add("delegation", self.get("delegation"))
        add("cron", self.get("cron"), provider="model_provider")
        add("fallback_model", self.get("fallback_model"))
        chain = self.get("fallback_providers", [])
        for index, node in enumerate(chain if isinstance(chain, list) else []):
            add(f"fallback_providers.{index}", node)
        auxiliary = self.get("auxiliary", {})
        for task, node in auxiliary.items() if isinstance(auxiliary, dict) else ():
            add(f"auxiliary.{task}", node)
        for job in self.jobs or []:
            add(f"job {job.get('name') or job['id']}", job)
        return found

    def resolve(self, folder: str) -> Path:
        return self.path / os.path.expandvars(os.path.expanduser(folder))

    @cached_property
    def skill_dirs(self) -> list[Path]:
        configured = [self.get("skills.create_dir"), *strings(self.get("skills.external_dirs"))]
        directories = [self.path / "skills", *map(self.resolve, strings(configured))]
        unique: dict[str, Path] = {}
        for path in directories:
            unique.setdefault(os.path.realpath(path), path)
        return list(unique.values())

    @cached_property
    def skills(self) -> list[Skill]:
        """Every skill the model can see here, highest precedence first."""
        local = self.path / "skills"
        manifest = read_text(local / ".bundled_manifest").splitlines()
        bundled = {line.partition(":")[0].strip() for line in manifest}
        try:
            hub = set(json.loads(read_text(local / ".hub" / "lock.json") or "{}")["installed"])
        except (ValueError, KeyError, TypeError):
            hub = set()
        disabled = set(strings(self.get("skills.disabled")))
        found = []
        for tier, directory in enumerate(self.skill_dirs):
            for path in skill_files(directory):
                name, description, body, platforms, error = parse_skill(path)
                known = {name, path.parent.name}
                if known & disabled or (platforms and THIS_PLATFORM not in platforms):
                    continue
                owner = "external" if tier else "user"
                if not tier and known & bundled:
                    owner = "bundled"
                elif not tier and known & hub:
                    owner = "hub"
                elif not os.access(path, os.W_OK):
                    owner = "system"  # such as a link to a skill from an OS package
                found.append(Skill(name, description, path, tier, owner, error, body))
        return found


def skill_files(directory: Path) -> list[Path]:
    found, seen = [], set()
    for root, dirs, files in os.walk(directory, followlinks=True):
        real = os.path.realpath(root)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        support = SKILL_SUPPORT_DIRS if "SKILL.md" in files else set()
        dirs[:] = [d for d in dirs if d[0] != "." and d not in SKIPPED_DIRS and d not in support]
        if "SKILL.md" in files:
            found.append(Path(root) / "SKILL.md")
    return sorted(found)


def parse_skill(path: Path) -> tuple[str, str, str, list[str], str | None]:
    """Return (name, description, body, platforms, error)."""
    text = read_text(path)
    match = re.match(r"---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)", text, re.DOTALL)
    if not match:
        return path.parent.name, "", text, [], "no YAML frontmatter"
    try:
        meta = parse_yaml(match[1])
    except (YAMLError, ValueError, RecursionError):
        return path.parent.name, "", match[2], [], "frontmatter is not valid YAML"
    meta = meta if isinstance(meta, dict) else {}
    fields = {k: v for k, v in meta.items() if isinstance(v, str) and v.strip()}
    absent = [key for key in ("name", "description") if key not in fields]
    error = f"frontmatter has no {' or '.join(absent)}" if absent else None
    description = " ".join(fields.get("description", "").split())
    platforms = [name.lower() for name in strings(meta.get("platforms"))]
    return fields.get("name", path.parent.name), description, match[2], platforms, error


def discover(home: Path) -> tuple[Profile, list[Profile]]:
    """Return (active profile, profiles in scope).

    The default profile sees every profile. A named profile sees only itself, so running
    Hygieia inside one profile never reads another profile's instructions or memory.
    """
    home = home.expanduser().resolve()
    if home.parent.name == "profiles":
        active = Profile(home.name, home)
        return active, [active]
    profiles = [Profile("default", home)]
    folder = home / "profiles"
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if path.name.startswith(".") or not path.is_dir():
            continue
        # An unreadable profile stays listed, so that the audit reports it instead of hiding it.
        hidden = not os.access(path, os.R_OK | os.X_OK)
        if hidden or any(os.path.isfile(path / marker) for marker in IDENTITY_FILES):
            profiles.append(Profile(path.name, path))
    return profiles[0], profiles
