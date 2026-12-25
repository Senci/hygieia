"""How the installed `hermes` and `claude` commands are found and read."""

import os
import subprocess
import sys

import hygieia
import pytest
from conftest import SKILL
from hyg import changes, providers
from hyg.home import Profile

REAL_VERSION, REAL_CLI = hygieia.hermes_version, providers.claude_cli.__wrapped__
pytestmark = pytest.mark.skipif(os.name != "posix", reason="uses shell scripts as commands")


@pytest.fixture
def command(tmp_path, monkeypatch):
    def create(name, script, folder="bin"):
        path = tmp_path / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)
        return path

    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    return create


def test_hermes_version(command):
    assert REAL_VERSION() is None
    command("hermes", "echo 'Hermes Agent v1.2.3 (2026.12.1) stable'")
    assert REAL_VERSION() == "1.2.3"
    command("hermes", "echo broken; exit 1")
    assert REAL_VERSION() is None


def test_claude_is_found_where_its_installer_puts_it(command, tmp_path):
    path = command("claude", "echo '2.1.354 (Claude Code)'", folder="user/.local/bin")
    assert REAL_CLI() == (str(path), (2, 1, 354))
    path.write_text("#!/bin/sh\necho unknown\n")
    assert REAL_CLI() == (str(path), None)


def test_a_failing_hermes_command_is_explained(command, home):
    profile = Profile("default", home.root)
    with pytest.raises(changes.ChangeError, match="not on PATH"):
        changes.run_hermes(profile, "config", "path")
    command("hermes", "echo out; echo 'no such key' >&2; exit 3")
    with pytest.raises(changes.ChangeError, match=r"(?s)hermes config path failed: .*no such key"):
        changes.run_hermes(profile, "config", "path")
    command("hermes", 'echo "$@"')
    assert changes.run_hermes(profile, "config", "path") == "-p default config path\n"


def bare_python(home, *args):
    """Run Hygieia like a terminal whose python3 has no extra packages."""
    script = str(SKILL / "scripts" / "hygieia.py")
    env = {"HOME": str(home.root.parent), "HERMES_HOME": str(home.root), "PATH": "/usr/bin:/bin"}
    command = [sys.executable, "-S", script, *args]
    return subprocess.run(command, env=env, capture_output=True, text=True)


def test_hermes_own_python_is_used_when_the_package_is_missing(home):
    result = bare_python(home, "audit")
    assert result.returncode == 1 and "pip install ruamel.yaml" in result.stderr
    for number, script in enumerate(
        (f'exec "{sys.executable}" "$@"', "exit 1")
    ):  # newest is broken
        path = home.write(
            f"installs/a/environments/{number}/venv/bin/python", f"#!/bin/sh\n{script}\n"
        )
        path.chmod(0o755)
        os.utime(path.parents[1], (number, number))
    result = bare_python(home, "audit")
    assert result.returncode == 0 and "some-provider / some-model" in result.stdout
    home.root = home.write("profiles/coder/SOUL.md", "x").parent  # found from a named profile too
    assert bare_python(home, "audit").returncode == 0
