"""Optional provider-specific checks.

Each check yields nothing unless the profile routes to its provider. To support another
provider, write one generator and add it to PROVIDER_CHECKS.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from functools import cache
from pathlib import Path

from .audit import Finding
from .home import Profile

# Checked 2026-12-24 against the plugin README (v0.5.10):
# https://github.com/NousResearch/hermes-official-plugins/tree/main/claude-subscription-directsdk
CLAUDE_SUBSCRIPTION = "claude-subscription-directsdk"
CLAUDE_COMMAND = "CLAUDE_SUBSCRIPTION_DIRECTSDK_COMMAND"
CLAUDE_MIN_CLI = {
    "opus-5-6": (2, 1, 354),
    "sonnet-5-6": (2, 1, 354),
    "fable-5-2": (2, 1, 321),
    "haiku-5-5": (2, 1, 293),
    "sonnet-5-5": (2, 1, 284),
    "opus-5-5": (2, 1, 280),
}
CLAUDE_CONFLICTS = (
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)
CLAUDE_DIRS = (".local/bin", ".claude/local", "bin", ".npm-global/bin", ".bun/bin", ".volta/bin")
REASONING_IN_REPLY = re.compile(
    r"\b(?:show|write|print|include|output|explain|share)\b[^.\n]{0,30}\b(?:your|full|the)\s+"
    r"(?:\w+\s+)?(?:reasoning|chain[- ]of[- ]thought|thought process|thinking)\b",
    re.IGNORECASE,
)
SHOUTING = re.compile(r"\b(?:CRITICAL|IMPORTANT|MUST|NEVER|ALWAYS|MANDATORY)\b")


def routes(p: Profile) -> Iterator[tuple[str, str, str]]:
    """(config key, provider, model) for every model slot the profile sets."""

    def slot(key: str, node, provider: str = "provider", model: str = "model"):
        if isinstance(node, dict) and (node.get(provider) or node.get(model)):
            yield key, str(node.get(provider) or ""), str(node.get(model) or "")

    yield from slot("model", p.get("model"), model="default")
    yield from slot("delegation", p.get("delegation"))
    yield from slot("cron", p.get("cron"), provider="model_provider")
    yield from slot("fallback_model", p.get("fallback_model"))
    chain = p.get("fallback_providers", [])
    for index, node in enumerate(chain if isinstance(chain, list) else []):
        yield from slot(f"fallback_providers.{index}", node)
    auxiliary = p.get("auxiliary", {})
    for task, node in auxiliary.items() if isinstance(auxiliary, dict) else ():
        yield from slot(f"auxiliary.{task}", node)


@cache
def claude_cli() -> tuple[str | None, tuple[int, ...] | None]:
    """(path, version) of the Claude Code CLI, searched the way the plugin does."""
    places = [str(Path.home() / d) for d in CLAUDE_DIRS] + ["/opt/homebrew/bin", "/usr/local/bin"]
    path = os.environ.get(CLAUDE_COMMAND) or shutil.which("claude")
    path = path or shutil.which("claude", path=os.pathsep.join(places))
    if not path:
        return None, None
    try:
        command = [path, "--version"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return path, None
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", result.stdout)
    return path, tuple(map(int, match.groups())) if match else None


def check_claude(p: Profile) -> Iterator[Finding]:
    slots = [
        (key, provider, model.lower().replace(".", "-"))
        for key, provider, model in routes(p)
        if "claude" in model.lower() or provider == "anthropic" or CLAUDE_SUBSCRIPTION in provider
    ]
    if not slots:
        return
    subscription = [slot for slot in slots if CLAUDE_SUBSCRIPTION in slot[1]]
    if subscription:
        yield from check_claude_subscription(p, subscription)
    if any(provider == "anthropic" for _, provider, _ in slots) and not p.variable(
        "ANTHROPIC_API_KEY"
    ):
        yield Finding(
            "info", "claude-billing", p.name, "config.yaml: provider anthropic",
            "no ANTHROPIC_API_KEY, so a Claude login here bills extra usage credits, "
            "not the plan's included allowance",
            f"To use the plan itself, install the {CLAUDE_SUBSCRIPTION} plugin.",
        )  # fmt: skip
    for source in p.sources:
        for number, text in source.units():
            if REASONING_IN_REPLY.search(text):
                yield Finding(
                    "medium", "claude-reasoning-request", p.name, f"{source.label}:{number}",
                    "asks for reasoning in the reply, which current Claude models can refuse",
                    "Remove it; thinking is returned separately.", key=f"{source.label} {text}",
                )  # fmt: skip
        if (count := len(SHOUTING.findall(source.text))) >= 5:
            yield Finding(
                "low", "claude-emphasis", p.name, source.label,
                f"{count} all-caps commands; current Claude models can overreact to them",
                "State the rule plainly and keep emphasis for true exceptions.",
            )  # fmt: skip


def check_claude_subscription(p: Profile, slots: list[tuple[str, str, str]]) -> Iterator[Finding]:
    path, version = claude_cli()
    if not path and not p.variable(CLAUDE_COMMAND):
        yield Finding(
            "high", "claude-cli-missing", p.name, "claude",
            "the subscription provider needs the Claude Code CLI",
            "Install it, then run `claude auth login`.",
        )  # fmt: skip
    for key, _, model in slots:
        needed = next((v for name, v in CLAUDE_MIN_CLI.items() if name in model), None)
        if version and needed and version < needed:
            yield Finding(
                "high", "claude-cli-old", p.name, f"config.yaml: {key}",
                f"{model} needs Claude Code {'.'.join(map(str, needed))}, "
                f"found {'.'.join(map(str, version))}",
                "Run `claude update`, then restart Hermes.",
            )  # fmt: skip
    if found := [name for name in CLAUDE_CONFLICTS if p.variable(name)]:
        yield Finding(
            "high", "claude-env-conflict", p.name, "environment",
            f"the subscription provider refuses to start with {', '.join(found)} set",
            "Unset it for this profile.",
        )  # fmt: skip
    strategies = p.get("credential_pool_strategies", {})
    for provider in sorted({provider for _, provider, _ in slots}):
        strategy = strategies.get(provider) if isinstance(strategies, dict) else None
        if strategy and strategy != "fill_first":
            yield Finding(
                "medium", "claude-pool-strategy", p.name,
                f"config.yaml: credential_pool_strategies.{provider}",
                f"{strategy} switches logins often, and each switch loses the prompt cache",
                "Use fill_first.",
            )  # fmt: skip


PROVIDER_CHECKS = (check_claude,)
