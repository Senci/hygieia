"""How the installed `hermes` and `claude` commands are found and read."""

import os

import hygieia
import pytest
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
