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

    plan = tmp_path / "plan.json"
    changes = [
        {"file": "SOUL.md", "old": "careful", "new": "calm"},
        {"config": "compression.threshold", "value": 0.6},
        {"config": "memory.write_approval", "value": True},
        {"config": "skills.disabled", "value": ["one", "two"]},
        {"config": "display.skin", "value": "default"},
    ]
    plan.write_text(json.dumps({"profile": "coder", "changes": changes}))
    undo = hygieia("apply", str(plan), "--yes").split("Applied as ")[1].split(".")[0]
    config = home.read_config("coder")
    assert config["compression"]["threshold"] == 0.6
    assert config["memory"]["write_approval"] is True
    assert config["skills"]["disabled"] == ["one", "two"]
    resolved = call("hermes", "-p", "coder", "config", "get", "compression.threshold", "--json")
    assert json.loads(resolved) == 0.6
    hygieia("rollback", undo, "--yes")
    assert "threshold" not in (home.read_config("coder").get("compression") or {})
    assert "careful" in (home.path("coder") / "SOUL.md").read_text()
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
