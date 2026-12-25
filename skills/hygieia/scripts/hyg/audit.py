"""Deterministic, read-only checks.

Findings name locations and never quote instruction text, memory or secret values, so a report
is safe to deliver to a chat channel. To add a check, write a generator and list it in CHECKS.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from .home import (
    CONFIG_PROMPTS,
    MEMORY,
    SOUL,
    USER,
    Profile,
    Source,
    leaves,
    lookup,
    read_text,
    strings,
)

SEVERITIES = ("high", "medium", "low", "info")
MEMORY_LIMITS = {
    MEMORY: ("memory.memory_char_limit", 2200),
    USER: ("memory.user_char_limit", 1375),
}
CONTEXT_FLOOR = 20_000  # smallest dynamic cap Hermes applies to a context file
SKILL_TEXT = {".md", ".txt", ".py", ".sh", ".js", ".ts", ".json", ".yaml", ".yml", ".toml"}
SKILL_MAX_LINES = 500  # Agent Skills specification

SECRET_KEY = re.compile(
    r"(?:^|[._-])(?:api_?keys?|access_?key|private_?key|token|secret|password|passwd|passphrase)$",
    re.IGNORECASE,
)
# Formats that Hermes 1.1.0 redacts (agent/redact.py), at lengths that names in prose don't reach.
SECRET_TEXT = re.compile(
    r"(?<![\w-])(?:"
    r"(?:sk|nvapi|GOCSPX|pypi|tvly|xapp|xox[a-eprs]|gl(?:pat|oas|dt|rt|rtr|cbt|ptt|ft|imt|agent|soat))"
    r"-(?=[\w-]*\d)[\w-]{20,}"
    r"|(?:pplx|fc|hsk|xai|fw)-[A-Za-z0-9]{20,}"
    r"|(?:gh[opusr]|hf|gsk|sk|[sr]k_live|sk_test|fal|bb_live|r8|npm|do[op]_v1|exa|syt|mem0|brv|ntn|fw"
    r"|fpk|glsa)_[A-Za-z0-9]{20,}"
    r"|github_pat_\w{30,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|\d{8,10}:[\w-]{35}"
    r"|SG\.[\w-]{20,}\.[\w-]{10,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})"
    r"|://[^\s/:@<{\"]+:[^\s/:@$<{\"]{6,}@"
)
SECRET_PHRASE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bBearer [\w.~+/-]{16,}")
LONG_TOKEN = re.compile(r"\S{16,}")  # looking only at these is much faster
# Placeholders, and paths to a key file.
NO_SECRET = re.compile(
    r"(?:no-key-required|not-needed|lm-studio|dummy[\w-]*)$|~/|/[\w.-]+/", re.IGNORECASE
)
ENV_REF = re.compile(r"\$\{(\w+)\}")
LOCAL_PATH = re.compile(
    r"(?<![\w/.:~$}>-])(?:~/|/(?:home|Users)/[^\s/]+/|/(?:etc|opt|srv|mnt|media|run|var|usr"
    r"|Applications|Library|Volumes)/)"
    r"[^\s\"'`()\[\],;|]+"
)
# Where drives are mounted. Without the drive nothing can be said about a path on it.
DRIVES = re.compile(r"(?:/run/media/[^/]+|/media/[^/]+|/mnt|/Volumes)/[^/]+")
JOB_HEALTHY = {"", "ok", "delivery_queued"}
SKILL_LINK = re.compile(r"(?<![\w/.-])(?:references|scripts|templates|assets)/[\w./-]+\.\w+")
NEGATIVE = re.compile(
    r"\b(?:never|don['\u2019]?t|do not|avoid|must not|no longer|stop|without|cannot)\b",
    re.IGNORECASE,
)
POLARITY = {"never", "always", "dont", "don", "do", "not", "avoid", "must", "should", "prefer"}
POLARITY |= {"t", "no", "longer", "stop", "please", "without", "cannot"}


@dataclass(frozen=True)
class Finding:
    severity: str
    check: str
    profile: str
    where: str
    message: str
    fix: str
    key: str = ""  # identity across runs, when `where` or `message` holds changing numbers

    @property
    def id(self) -> str:
        identity = "\0".join(
            (self.profile, self.check, self.key or f"{self.where}\0{self.message}")
        )
        return hashlib.sha256(identity.encode()).hexdigest()[:12]


def has_secret(text: str) -> bool:
    """Whether a credential is in the text. "ghp_xxxxxxxx" in an example is none."""
    if ("Bearer " in text or "-----BEGIN " in text) and SECRET_PHRASE.search(text):
        return True
    found = (
        match[0] for token in LONG_TOKEN.findall(text) for match in SECRET_TEXT.finditer(token)
    )
    return any(not re.search(r"(.)\1{5}", secret) for secret in found)


def mask(text: str) -> str:
    """For everything that is printed: names, paths and settings may hold a credential too."""
    return SECRET_TEXT.sub("[credential]", text)


def safe_line(text: str) -> str:
    """Masked, and without line breaks or control characters that could forge a report line."""
    return "".join(char if char.isprintable() else " " for char in mask(text))


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.lower()))


def overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def opposed(a: set[str], b: set[str]) -> bool:
    """Whether two rules are about the same thing, even if one of them says more about it."""
    small = min(len(a), len(b))
    return small >= 2 and (overlap(a, b) >= 0.6 or (small >= 4 and len(a & b) / small >= 0.8))


def check_access(p: Profile) -> Iterator[Finding]:
    """An unreadable file must not look like a healthy one."""
    for path in (p.path, *(p.path / label for label in (SOUL, MEMORY, USER))):
        if os.path.lexists(path) and not os.access(path, os.R_OK):
            where = "." if path == p.path else path.relative_to(p.path).as_posix()
            yield Finding(
                "medium", "unreadable", p.name, where, "could not be read, so it was not checked",
                "Run Hygieia as the user who owns this profile, or fix the permissions.",
            )  # fmt: skip


def check_config(p: Profile) -> Iterator[Finding]:
    where = "config.yaml"
    if p.config_error:
        yield Finding(
            "high", "config-invalid", p.name, where, p.config_error,
            "Repair the file; until then Hermes runs on its last good copy or defaults.",
        )  # fmt: skip
    missing = object()
    pinned = [
        key
        for key, value in leaves(p.user_config)
        if (managed := lookup(p.managed_config, key, missing)) is not missing and managed != value
    ]
    if pinned:
        yield Finding(
            "low", "config-overridden", p.name, where,
            f"managed scope overrides: {', '.join(pinned)}",
            "These values have no effect. Remove them or ask your administrator.",
        )  # fmt: skip
    for key, value in leaves(p.user_config):
        if key in CONFIG_PROMPTS:
            continue  # checked as instructions
        text = " ".join(strings(value))
        named = SECRET_KEY.search(key) and len(text) >= 8 and "${" not in text
        if (named and not NO_SECRET.match(text)) or has_secret(text):
            yield Finding(
                "high", "config-secret", p.name, f"{where}: {key}", "plaintext credential",
                "Move the value to .env, refer to it as ${NAME}, and replace the credential: old "
                "copies stay in backups/config.",
            )  # fmt: skip
        for name in ENV_REF.findall(text):
            if p.variable(name) is None:
                yield Finding(
                    "low", "config-unset-variable", p.name, f"{where}: {key}",
                    f"${{{name}}} is not set in .env or this environment",
                    "Set it, or ignore this if a secret manager supplies it.",
                )  # fmt: skip
    if p.working_dir and not os.path.isdir(p.working_dir):
        yield Finding(
            "medium", "cwd-missing", p.name, f"{where}: terminal.cwd", "directory does not exist",
            "Point it at the current project path or unset it.",
        )  # fmt: skip


def check_permissions(p: Profile) -> Iterator[Finding]:
    if os.name != "posix" or not p.path.stat().st_mode & (stat.S_IXGRP | stat.S_IXOTH):
        return  # nobody else can get into this folder
    for path in sorted([*p.path.glob(".env*"), p.path / "auth.json"]):
        if path.suffix in (".lock", ".example") or not path.is_file():
            continue
        if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            yield Finding(
                "medium", "secrets-readable", p.name, path.name, "other users can access this file",
                "Run chmod 600 on it.",
            )  # fmt: skip


def check_instructions(p: Profile) -> Iterator[Finding]:
    for label, key in ((MEMORY, "memory.memory_enabled"), (USER, "memory.user_profile_enabled")):
        if not p.get(key, True) and (size := len(read_text(p.path / label).strip())):
            yield Finding(
                "info", "memory-switched-off", p.name, label,
                f"{size:,} characters that the model never sees, because {key} is off",
                "Ignore this if intended.", key=label,
            )  # fmt: skip
    cap = p.limit("context_file_max_chars", 0)
    for source in p.sources:
        yield from check_text(p, source)
        if source.label in MEMORY_LIMITS:
            yield from check_memory_size(p, source)
        elif source.path.name != "config.yaml" and len(source.text) > (cap or CONTEXT_FLOOR):
            effect = "is truncated" if cap else "may be truncated on small-context models"
            yield Finding(
                "medium" if cap else "low", "instructions-long", p.name, source.label,
                f"{len(source.text):,} characters; anything over {cap or CONTEXT_FLOOR:,} {effect}",
                "Move task-specific guidance into a skill.", key=source.label,
            )  # fmt: skip
    loaded, ignored = p.context
    for path in ignored:
        text = read_text(path).strip()
        if text and not text.startswith("@") and text not in {read_text(f).strip() for f in loaded}:
            yield Finding(
                "low", "context-ignored", p.name, str(path),
                f"never loaded, because {loaded[0].name} takes precedence",
                "Merge what matters into the loaded file.",
            )  # fmt: skip


def check_text(p: Profile, source: Source) -> Iterator[Finding]:
    for number, line in enumerate(source.text.splitlines(), 1):
        if has_secret(line):
            yield Finding(
                "high", "instructions-secret", p.name, f"{source.label}:{number}",
                "looks like a credential, and is sent to the model",
                "Move it to .env, then rotate it.", key=source.label,
            )  # fmt: skip
    for number, text in source.units():
        if missing := dead_paths(text):
            yield Finding(
                "low", "path-missing", p.name, f"{source.label}:{number}",
                f"path {', '.join(map(str, missing))} in this statement is not on this machine",
                "Update or remove the statement.",
                key=" ".join([source.label, *missing.values()]),
            )  # fmt: skip


def check_jobs(p: Profile) -> Iterator[Finding]:
    """`hermes cron doctor` says more about active jobs, but skips paused ones."""
    where = "cron/jobs.json"
    if p.jobs is None:
        yield Finding(
            "medium", "jobs-unreadable", p.name, where, "could not be read, so no job was checked",
            "Run `hermes cron doctor` for this profile.",
        )  # fmt: skip
    for job in p.jobs or []:
        label = f"{where}: {job.get('name') or job['id']}"
        if prompt := "".join(strings(job.get("prompt"))):
            yield from check_text(p, Source(label, p.path / where, prompt))
        status = str(job.get("last_status") or "").lower()
        if status not in JOB_HEALTHY:
            active = job.get("enabled") is not False
            outcome = "report was not delivered" if status == "delivery_failed" else "run failed"
            yield Finding(
                "medium" if active else "low", "job-failed", p.name, label,
                f"its last {outcome}" + ("" if active else ", and it is switched off"),
                "See `hermes -p PROFILE cron list --all`, then repair, resume or remove it.",
            )  # fmt: skip


def unmounted(path: str) -> bool:
    drive = DRIVES.match(path)
    return bool(drive) and not (os.path.isdir(drive[0]) and os.listdir(drive[0]))


def dead_paths(text: str) -> dict[int, str]:
    """Missing local paths by their position in the text, counted from 1."""

    def missing(value: str) -> bool:
        path = Path(os.path.expanduser(value))
        try:
            if os.path.lexists(path) or unmounted(value):
                return False
            # The match ends at a space, so "Application" may be "Application Support".
            return not any(path.parent.glob(f"{path.name} *"))
        except (OSError, ValueError):
            return False

    # "app.py:12" and "notes.md#top" point into a file, "/usr/lib:/usr/bin" is a list.
    found = [re.sub(r"(?::\d+)+$|#.*|:/.*", "", m.rstrip(".:!?")) for m in LOCAL_PATH.findall(text)]
    # Placeholders and patterns such as ~/<name>, /home/$USER or *.conf name no single path.
    return {
        number: path
        for number, path in enumerate(found, 1)
        if not set(path) & set("<>{}$*…") and "YYYY" not in path and missing(path)
    }


def check_memory_size(p: Profile, source: Source) -> Iterator[Finding]:
    limit = p.limit(*MEMORY_LIMITS[source.label])
    used = len(source.text.strip())
    if used >= 0.8 * limit:
        over = used > limit
        longest = sorted(sorted(source.units(), key=lambda unit: -len(unit[1]))[:2])
        lines = ", ".join(str(line) for line, _ in longest)
        yield Finding(
            "high" if over else "low", "memory-over-limit" if over else "memory-nearly-full",
            p.name, source.label,
            f"{used:,} of {limit:,} characters; longest entries: lines {lines}",
            "Consolidate entries; new ones are rejected at the limit.", key=source.label,
        )  # fmt: skip


def check_statements(p: Profile) -> Iterator[Finding]:
    """Repeated and possibly contradictory statements across everything always in the prompt."""
    units = [
        (f"{source.label}:{line}", text, words(text), bool(NEGATIVE.search(text)))
        for source in p.sources
        for line, text in source.units()
    ]
    groups: list[list[int]] = []
    for a, b in combinations(range(len(units)), 2):
        (where_a, text_a, words_a, not_a), (where_b, text_b, words_b, not_b) = units[a], units[b]
        if not_a != not_b:
            core_a, core_b = words_a - POLARITY, words_b - POLARITY
            if opposed(core_a, core_b):
                yield Finding(
                    "medium", "possible-conflict", p.name, f"{where_a}, {where_b}",
                    "similar statements with opposite direction",
                    "Read both and keep the one that is right.",
                    key="\0".join(sorted((text_a, text_b))),
                )  # fmt: skip
        elif min(len(words_a), len(words_b)) >= 4 and overlap(words_a, words_b) >= 0.7:
            group = next((g for g in groups if a in g or b in g), None)
            if group is None:
                groups.append([a, b])
            else:
                group.extend({a, b} - set(group))
    for group in groups:
        yield Finding(
            "medium", "duplicate-statement", p.name, ", ".join(units[i][0] for i in sorted(group)),
            f"{len(group)} statements with nearly the same wording",
            "Keep one if they agree. If they differ in meaning, find out which is right.",
            key="\0".join(sorted(units[i][1] for i in group)),
        )  # fmt: skip


def check_skills(p: Profile) -> Iterator[Finding]:
    def label(skill) -> str:
        try:
            return skill.path.relative_to(p.path).parent.as_posix()
        except ValueError:
            return str(skill.path.parent)

    by_name = defaultdict(list)
    for skill in p.skills:
        by_name[skill.name].append(skill)
    for name, copies in by_name.items():
        first, *rest = copies
        for other in rest:
            # Identical copies in one folder are fine for Hermes: the shallowest is used.
            same_tier = other.tier == first.tier and other.body != first.body
            yield Finding(
                "medium" if same_tier else "low",
                "skill-ambiguous" if same_tier else "skill-shadowed",
                p.name, f"{label(first)}, {label(other)}",
                f"two skills are named {name}; "
                + ("loading it by name fails" if same_tier else "only the first is used"),
                "Rename or remove one.",
            )  # fmt: skip

    for folder in strings(p.get("skills.external_dirs")):
        if not p.resolve(folder).is_dir():
            yield Finding(
                "medium", "skill-folder-missing", p.name, "config.yaml: skills.external_dirs",
                f"{folder} does not exist, so its skills are not available",
                "Correct the path or remove it from the list.", key=folder,
            )  # fmt: skip

    width = p.limit("skills.index_desc_limit", 60)
    own = [skill for skill in p.skills if skill.owner in ("user", "external")]
    for skill in own:
        if skill.error:
            yield Finding(
                "medium", "skill-invalid", p.name, label(skill), skill.error,
                "Fix the frontmatter; the skill index depends on it.",
            )  # fmt: skip
        folder = skill.path.parent
        for file, number in secret_lines(folder):
            yield Finding(
                "high", "skill-secret", p.name, f"{label(skill)}/{file}:{number}",
                "looks like a credential; the model sees it when it uses this skill",
                "Move it to .env, then rotate it.", key=f"{label(skill)}/{file}",
            )  # fmt: skip
        links = {link for link in SKILL_LINK.findall(skill.body) if not (folder / link).exists()}
        # Only a skill that ships support files can have a broken link to one.
        if links and any((folder / link.split("/")[0]).is_dir() for link in links):
            yield Finding(
                "low", "skill-broken-link", p.name, label(skill),
                f"refers to missing files: {', '.join(sorted(links))}", "Restore or unlink them.",
            )  # fmt: skip

        if skill.body.count("\n") > SKILL_MAX_LINES:
            yield Finding(
                "low", "skill-long", p.name, label(skill),
                f"loads more than {SKILL_MAX_LINES} lines at once",
                "Move detail into references/.",
            )  # fmt: skip
        if len(skill.description) > width:
            yield Finding(
                "low", "skill-description-cut", p.name, label(skill),
                f"description is longer than the {width} characters the model sees",
                "Put the trigger first and shorten it.",
            )  # fmt: skip

    bodies = [(skill, words(skill.body)) for skill in p.skills]
    for (a, words_a), (b, words_b) in combinations(bodies, 2):
        if a.name == b.name or {a.owner, b.owner} <= {"bundled", "hub"}:
            continue
        small, large = sorted((len(words_a), len(words_b)))
        if small >= 40 and small / large >= 0.8 and overlap(words_a, words_b) >= 0.8:
            yield Finding(
                "medium", "skill-duplicate", p.name, f"{label(a)}, {label(b)}",
                "bodies are nearly the same", "Merge them.",
            )  # fmt: skip


def secret_lines(folder: Path) -> Iterator[tuple[str, int]]:
    """(file, line) of credentials in a skill's text files."""
    for path in sorted(folder.rglob("*"), key=Path.as_posix):  # same order on Windows
        if path.suffix in SKILL_TEXT and path.is_file() and path.stat().st_size < 500_000:
            text = read_text(path)
            for number, line in enumerate(text.splitlines() if has_secret(text) else (), 1):
                if has_secret(line):
                    yield path.relative_to(folder).as_posix(), number


def check_across(profiles: list[Profile]) -> Iterator[Finding]:
    """Skills copied between profiles, where one copy can go stale."""
    copies = defaultdict(list)
    for profile in profiles:
        for skill in profile.skills:
            if skill.owner == "user":
                real = os.path.realpath(skill.path)
                copies[skill.name].append((profile.name, skill.body.strip(), real))
    for name, found in sorted(copies.items()):
        versions = defaultdict(set)
        for profile, body, _ in found:
            versions[body].add(profile)
        owners = ", ".join(sorted(set().union(*versions.values())))
        if len({real for _, _, real in found}) == 1 or ", " not in owners:
            continue  # links to one skill, or copies inside one profile
        same = len(versions) == 1
        groups = " / ".join(sorted(", ".join(sorted(names)) for names in versions.values()))
        yield Finding(
            "info" if same else "low", "skill-copied" if same else "skill-drifted", "all", name,
            f"identical copies in {owners}" if same else f"{len(versions)} versions: {groups}",
            "Share one copy through skills.external_dirs, if they should stay equal.",
            key=name,  # the same problem, whichever profiles are looked at
        )  # fmt: skip


CHECKS = (
    check_access,
    check_config,
    check_permissions,
    check_instructions,
    check_jobs,
    check_statements,
    check_skills,
)


def audit(profiles: list[Profile], provider_checks=()) -> list[Finding]:
    jobs = []
    for p in profiles:
        open_to_us = os.access(p.path, os.R_OK | os.X_OK)
        checks = (*CHECKS, *provider_checks) if open_to_us else (check_access,)
        jobs += [(check, p, p.name) for check in checks]
    found = []
    for check, subject, name in [*jobs, (check_across, profiles, "all")]:
        try:
            found += check(subject)
        except Exception as exc:  # one odd file must not hide every other finding
            problem = f"could not finish ({type(exc).__name__})"
            fix = "Look for an unusual or unreadable file in this profile."
            found.append(Finding("medium", "check-failed", name, check.__name__, problem, fix))
    unique = {finding.id: finding for finding in found}
    return sorted(unique.values(), key=lambda f: (SEVERITIES.index(f.severity), f.check, f.profile))


def overview(p: Profile) -> dict:
    """What each profile runs on, where that came from, and its always-loaded text."""
    sizes = {source.label: len(source.text.strip()) for source in p.sources}
    width = p.limit("skills.index_desc_limit", 60)
    index = {s.name: len(s.name) + min(len(s.description), width) + 8 for s in p.skills}
    return {
        "profile": p.name,
        "path": str(p.path),
        "model": p.get("model.default"),
        "model_from": p.origin("model.default"),
        "provider": p.get("model.provider"),
        "provider_from": p.origin("model.provider"),
        "routes": {
            key: f"{provider or 'auto'} / {model or 'default'}"
            for key, provider, model in p.routes
            if key != "model" and (model or provider != "auto")
        },
        "memory_provider": p.get("memory.provider") or "built-in",
        "chars": {
            "soul": sizes.pop(SOUL, 0),
            "memory": sizes.pop(MEMORY, 0),
            "user": sizes.pop(USER, 0),
            "config": sum(sizes.pop(f"config.yaml: {key}", 0) for key in CONFIG_PROMPTS),
            "project_context": sum(sizes.values()),
            "skill_index_estimate": sum(index.values()),
        },
        "skills": len(index),
    }
