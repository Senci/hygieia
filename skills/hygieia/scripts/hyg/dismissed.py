"""Findings the user has judged once and does not want to see again.

Kept in the home that is audited. A finding returns by itself when its place or message changes.
"""

from __future__ import annotations

import json
from pathlib import Path

from .audit import Finding
from .changes import ChangeError, private_dir, write

FILE = "hygieia/dismissed.json"


def load(base: Path, strict: bool = False) -> dict[str, dict[str, str]]:
    """{finding ID: details}. A damaged list hides nothing, and is never overwritten."""
    try:
        data = json.loads((base / FILE).read_text(encoding="utf-8"))
        return {
            key: {k: str(item[k]) for k in ("check", "where", "reason")}
            for key, item in data.items()
        }
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        if strict:
            raise ChangeError(f"{FILE} is unreadable; repair or delete it") from None
        return {}


def save(base: Path, items: dict[str, dict[str, str]]) -> None:
    private_dir((base / FILE).parent)
    write(base / FILE, json.dumps(items, indent=2, ensure_ascii=False) + "\n")


def listing(items: dict[str, dict[str, str]]) -> str:
    groups: dict = {}
    for item in items.values():
        groups.setdefault((item["check"], item["reason"]), set()).add(item["where"])
    lines = [f"{check}: {', '.join(sorted(w))}\n    {why}" for (check, why), w in groups.items()]
    return "\n".join(lines) or "Nothing is dismissed."


def add(base: Path, findings: list[Finding], reason: str) -> str:
    """`findings` are the open ones that the user's choice matched."""
    if not findings:
        raise ChangeError("no open finding matches")
    if any(finding.severity == "high" for finding in findings):
        raise ChangeError("a finding rated high can't be dismissed")
    new = {f.id: {"check": f.check, "where": f.where, "reason": reason} for f in findings}
    save(base, load(base, strict=True) | new)
    return f"Dismissed:\n{listing(new)}"


def undo(base: Path, check: str, where: str) -> str:
    items = load(base, strict=True)
    chosen = {k: i for k, i in items.items() if i["check"] == check and where in i["where"]}
    if not chosen:
        raise ChangeError("no dismissal matches")
    save(base, {key: item for key, item in items.items() if key not in chosen})
    return f"Reported again from now on:\n{listing(chosen)}"
