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

from .home import MEMORY, SOUL, USER, Profile, Source, leaves, lookup, read_text, strings

SEVERITIES = ("high", "medium", "low", "info")
MEMORY_LIMITS = {
    MEMORY: ("memory.memory_char_limit", 2200),
    USER: ("memory.user_char_limit", 1375),
}
CONTEXT_FLOOR = 20_000  # smallest dynamic cap Hermes applies to a context file
SKILL_MAX_LINES = 500  # Agent Skills specification

SECRET_KEY = re.compile(
    r"(?:^|[._-])(?:api_?key|access_?key|token|secret|password|passwd)$", re.IGNORECASE
)
SECRET_TEXT = re.compile(
    r"\b(?:sk-[\w-]{20,}|gh[pousr]_\w{30,}|github_pat_\w{30,}|glpat-[\w-]{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[abprs]-[\w-]{20,}|AIza[\w-]{35}|\d{8,10}:[\w-]{35})\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bBearer [\w.~+/-]{16,}|://[^\s/:@]+:[^\s/:@$]{6,}@"
)
NO_SECRET = re.compile(r"(?:no-key-required|not-needed|lm-studio|dummy[\w-]*)$", re.IGNORECASE)
ENV_REF = re.compile(r"\$\{(\w+)\}")
LOCAL_PATH = re.compile(
    r"(?<![\w/.:~$}>-])(?:~/|/(?:home|Users)/[^\s/]+/|/(?:etc|opt|srv|mnt|media|run|var|usr)/)"
    r"[^\s\"'`()\[\],;|]+"
)
SKILL_LINK = re.compile(r"(?<![\w/.-])(?:references|scripts|templates|assets)/[\w./-]+\.\w+")
NEGATIVE = re.compile(
    r"\b(?:never|don['\u2019]?t|do not|avoid|must not|no longer|stop)\b", re.IGNORECASE
)
POLARITY = {"never", "always", "dont", "don", "do", "not", "avoid", "must", "should", "prefer"}
POLARITY |= {"t", "no", "longer", "stop", "please"}


@dataclass(frozen=True)
class Finding:
    severity: str
    check: str
    profile: str
    where: str
    message: str
    fix: str
    key: str = ""  # identity across runs, when `where` holds line numbers

    @property
    def id(self) -> str:
        identity = "\0".join((self.profile, self.check, self.key or self.where))
        return hashlib.sha256(identity.encode()).hexdigest()[:12]


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.lower()))


def overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def listing(names: list[str], limit: int = 8) -> str:
    rest = len(names) - limit
    return ", ".join(names[:limit]) + (f" and {rest} more" if rest > 0 else "")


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
        text = " ".join(strings(value))
        named = SECRET_KEY.search(key) and len(text) >= 8 and "${" not in text
        if (named and not NO_SECRET.match(text)) or SECRET_TEXT.search(text):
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
                f"chmod 600 {path}",
            )  # fmt: skip


def check_instructions(p: Profile) -> Iterator[Finding]:
    for label, key in ((MEMORY, "memory.memory_enabled"), (USER, "memory.user_profile_enabled")):
        if not p.get(key, True) and (size := len(read_text(p.path / label).strip())):
            yield Finding(
                "info", "memory-switched-off", p.name, label,
                f"{size:,} characters that the model never sees, because {key} is off",
                "Ignore this if intended.",
            )  # fmt: skip
    cap = p.limit("context_file_max_chars", 0)
    for source in p.sources:
        for number, line in enumerate(source.text.splitlines(), 1):
            if SECRET_TEXT.search(line):
                yield Finding(
                    "high", "instructions-secret", p.name, f"{source.label}:{number}",
                    "looks like a credential; it is sent to the model in every session",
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
        if source.label in MEMORY_LIMITS:
            yield from check_memory_size(p, source)
        elif len(source.text) > (cap or CONTEXT_FLOOR):
            effect = "is truncated" if cap else "may be truncated on small-context models"
            yield Finding(
                "medium" if cap else "low", "instructions-long", p.name, source.label,
                f"{len(source.text):,} characters; anything over {cap or CONTEXT_FLOOR:,} {effect}",
                "Move task-specific guidance into a skill.",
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


def dead_paths(text: str) -> dict[int, str]:
    """Missing local paths by their position in the text, counted from 1."""

    def missing(value: str) -> bool:
        path = Path(os.path.expanduser(value))
        try:
            # The match ends at a space, so "Application" may be "Application Support".
            return not os.path.lexists(path) and not any(path.parent.glob(f"{path.name} *"))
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
        yield Finding(
            "high" if over else "low", "memory-over-limit" if over else "memory-nearly-full",
            p.name, source.label, f"{used:,} of {limit:,} characters",
            "Consolidate entries; new ones are rejected at the limit.",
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
            if min(len(core_a), len(core_b)) >= 2 and overlap(core_a, core_b) >= 0.6:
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

    own = [skill for skill in p.skills if skill.owner in ("user", "external")]
    for skill in own:
        if skill.error:
            yield Finding(
                "medium", "skill-invalid", p.name, label(skill), skill.error,
                "Fix the frontmatter; the skill index depends on it.",
            )  # fmt: skip
        folder = skill.path.parent
        links = {link for link in SKILL_LINK.findall(skill.body) if not (folder / link).exists()}
        # Only a skill that ships support files can have a broken link to one.
        if links and any((folder / link.split("/")[0]).is_dir() for link in links):
            yield Finding(
                "low", "skill-broken-link", p.name, label(skill),
                f"refers to missing files: {', '.join(sorted(links))}", "Restore or unlink them.",
            )  # fmt: skip

    if long := sorted(s.name for s in own if s.body.count("\n") > SKILL_MAX_LINES):
        yield Finding(
            "low", "skill-long", p.name, "skills",
            f"{len(long)} skills load more than {SKILL_MAX_LINES} lines at once: {listing(long)}",
            "Move detail into references/.", key=" ".join(long),
        )  # fmt: skip
    width = p.limit("skills.index_desc_limit", 60)
    if cut := sorted(skill.name for skill in own if len(skill.description) > width):
        yield Finding(
            "low", "skill-description-cut", p.name, "skills",
            f"{len(cut)} descriptions exceed the {width} characters the model sees: {listing(cut)}",
            "Put the trigger first and shorten them.", key=" ".join(cut),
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


def check_across(profiles: list[Profile]) -> Iterator[Finding]:
    """Skills copied between profiles, where one copy can go stale."""
    copies = defaultdict(list)
    for profile in profiles:
        for skill in profile.skills:
            if skill.owner == "user":
                real = os.path.realpath(skill.path)
                copies[skill.name].append((profile.name, skill.body.strip(), real))
    groups = defaultdict(list)
    for name, found in sorted(copies.items()):
        owners = sorted({profile for profile, _, _ in found})
        if len(owners) > 1 and len({real for _, _, real in found}) > 1:  # not links to one skill
            same = len({body for _, body, _ in found}) == 1
            groups[same, ", ".join(owners)].append(name)
    for (same, owners), names in groups.items():
        yield Finding(
            "info" if same else "low", "skill-copied" if same else "skill-drifted", "all", owners,
            f"{len(names)} skills are {'identical copies' if same else 'copies that differ'}: "
            + listing(names),
            "Share one copy through skills.external_dirs, if they should stay equal.",
            key=" ".join([owners, *names]),
        )  # fmt: skip


CHECKS = (
    check_access,
    check_config,
    check_permissions,
    check_instructions,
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
    return sorted(unique.values(), key=lambda f: (SEVERITIES.index(f.severity), f.profile, f.check))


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
        "memory_provider": p.get("memory.provider") or "built-in",
        "chars": {
            "soul": sizes.pop(SOUL, 0),
            "memory": sizes.pop(MEMORY, 0),
            "user": sizes.pop(USER, 0),
            "project_context": sum(sizes.values()),
            "skill_index_estimate": sum(index.values()),
        },
        "skills": len(index),
    }
