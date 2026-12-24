"""Contract test against the installed `hermes`, in a throwaway home. Opt-in: it is slow."""

import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import SKILL, Home

pytestmark = pytest.mark.skipif(
    not os.environ.get("HYGIEIA_REAL_HERMES"), reason="set HYGIEIA_REAL_HERMES=1 to run"
)


def test_native_contract(tmp_path):
    home = Home(tmp_path / "user" / ".hermes")
    home.write("SOUL.md", "You are a careful assistant.\n")
    home.write("SOUL.md", "You are a careful coder.\n", "coder")
    shutil.copytree(SKILL, home.root / "skills" / "hygieia")
    keep = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP") if k in os.environ}
    user = str(tmp_path / "user")
    env = {**keep, "HOME": user, "USERPROFILE": user, "HERMES_HOME": str(home.root)}
    env["HERMES_MANAGED_DIR"] = str(tmp_path / "managed")

    def call(*command):
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=600)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def hygieia(*args):
        script = home.root / "skills" / "hygieia" / "scripts" / "hygieia.py"
        return call(sys.executable, str(script), *args)

    call("hermes", "config", "path")  # first run prepares the home
    assert "hygieia" in call("hermes", "skills", "list")

    call("hermes", "-p", "coder", "config", "set", "agent.max_turns", "40")
    config = home.path("coder") / "config.yaml"
    original = config.read_bytes()

    def apply(*settings):
        changes = [{"config": k, "old": o, "new": n, "reason": "test"} for k, o, n in settings]
        changes.append({"file": "SOUL.md", "old": "careful", "new": "calm", "reason": "test"})
        plan = tmp_path / "plan.json"
        plan.write_text(json.dumps({"profile": "coder", "changes": changes}), encoding="utf-8")
        script = home.root / "skills" / "hygieia" / "scripts" / "hygieia.py"
        command = [sys.executable, str(script), "apply", str(plan), "--yes"]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=600)

    done = apply(
        ("compression.threshold", None, 0.6),
        ("memory.memory_enabled", None, False),
        ("skills.disabled", None, ["one", "zwei \U0001f600"]),
        ("agent.reasoning_effort", None, "low"),
        ("agent.max_turns", 40, None),
    )
    assert done.returncode == 0, done.stderr
    changed = home.read_config("coder")
    assert changed["compression"]["threshold"] == 0.6
    assert changed["memory"]["memory_enabled"] is False
    assert changed["skills"]["disabled"] == ["one", "zwei \U0001f600"]
    assert "max_turns" not in changed.get("agent", {})
    resolved = call("hermes", "-p", "coder", "config", "get", "compression.threshold", "--json")
    assert json.loads(resolved) == 0.6
    hygieia("rollback", done.stdout.split("Applied as ")[1].split(".")[0], "--yes")
    assert config.read_bytes() == original
    assert "careful" in (home.path("coder") / "SOUL.md").read_text()

    refused = apply(("agent.reasoning_effort", None, "none"))  # Hermes stores this as null
    assert refused.returncode == 1 and "stored something else" in refused.stderr
    assert config.read_bytes() == original
    assert "calm" not in (home.root / "SOUL.md").read_text()

    hygieia("schedule", "--yes")
    listed = call("hermes", "cron", "list")
    assert "hygieia-weekly" in listed and "hygieia-monthly" in listed
    assert "already match" in hygieia("schedule", "--yes")
    jobs = json.loads((home.root / "cron" / "jobs.json").read_text())["jobs"]
    weekly = next(job["id"] for job in jobs if job["name"] == "hygieia-weekly")
    call("hermes", "cron", "run", weekly)  # Hermes' own interpreter and environment
    assert (home.root / "hygieia" / "snapshot.json").is_file()
    call("hermes", "config", "set", "skills.config.hygieia.weekly", "0 7 * * 5")
    call("hermes", "config", "set", "skills.config.hygieia.monthly", "")
    hygieia("schedule", "--yes")
    listed = call("hermes", "cron", "list")
    assert "0 7 * * 5" in listed and "hygieia-monthly" not in listed
