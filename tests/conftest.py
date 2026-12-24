import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "hygieia"
sys.path.insert(0, str(SKILL / "scripts"))

import hygieia  # noqa: E402
from hyg import changes, providers, schedule  # noqa: E402
from hyg.home import load_yaml, parse_yaml  # noqa: E402


class Home:
    """Builds a synthetic Hermes home."""

    def __init__(self, root: Path):
        self.root = root

    def path(self, profile="default") -> Path:
        return self.root if profile == "default" else self.root / "profiles" / profile

    def write(self, name, text, profile="default") -> Path:
        path = self.path(profile) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        if name.startswith(".env"):
            path.chmod(0o600)
        return path

    def config(self, data, profile="default") -> Path:
        return self.write("config.yaml", json.dumps(data, indent=2), profile)  # JSON is YAML

    def read_config(self, profile="default") -> dict:
        return load_yaml(self.path(profile) / "config.yaml")[0]

    def skill(self, name, body="Body.", profile="default", folder=None, description="Does it."):
        text = f"---\nname: {name}\ndescription: {description}\n---\n{body}\n"
        return self.write(f"{folder or 'skills/' + name}/SKILL.md", text, profile)

    def files(self) -> dict:
        found = {}
        for path in sorted(self.root.rglob("*")):
            stat = path.stat()
            content = path.read_bytes() if path.is_file() else None
            found[str(path)] = (stat.st_mtime_ns, stat.st_mode, content)
        return found


class FakeHermes:
    """Stands in for `hermes config` and `hermes cron`, with the real CLI's quirks."""

    def __init__(self):
        self.calls = []
        self.fail_on = None
        self.side_effect = None

    def __call__(self, profile, *args):
        self.calls.append(args)
        if self.fail_on and self.fail_on in args:
            raise changes.ChangeError("hermes failed")
        return getattr(self, args[0])(profile, *args[1:])

    def config(self, profile, action, key=None, value=None):
        path = profile.path / "config.yaml"
        if action == "path":
            return f"{path}\n"
        data = load_yaml(path)[0]
        *parents, leaf = key.split(".")
        node = data
        for part in parents:
            node = node.setdefault(part, {})
        if action == "unset":
            del node[leaf]
        else:
            node[leaf] = None if value == "none" else parse_yaml(value)
        if self.side_effect:
            self.side_effect(data)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return ""

    def cron(self, profile, action, target, *rest):
        path = profile.path / "cron" / "jobs.json"
        path.parent.mkdir(exist_ok=True)
        jobs = json.loads(path.read_text())["jobs"] if path.exists() else []
        options = {rest[i]: rest[i + 1] for i in range(len(rest) - 1) if rest[i][:2] == "--"}
        if action == "remove":
            jobs = [job for job in jobs if job["id"] != target]
        elif action == "edit":
            job = next(job for job in jobs if job["id"] == target)
            job["schedule"]["expr"], job["deliver"] = options["--schedule"], options["--deliver"]
            job["prompt"] = options.get("--prompt", job["prompt"])
        else:
            name = options["--name"]
            schedule = {"kind": "cron", "expr": target}
            prompt = rest[0] if rest[0][:2] != "--" else ""
            deliver = options["--deliver"]
            job = {"id": name[-3:], "name": name, "schedule": schedule, "deliver": deliver}
            jobs.append({**job, "prompt": prompt})
        path.write_text(json.dumps({"jobs": jobs}))
        return ""


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No test may see the developer's Hermes home, credentials or Claude CLI."""
    for name in list(os.environ):
        if name.startswith(("HERMES", "ANTHROPIC", "CLAUDE")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(tmp_path / "managed"))
    monkeypatch.setattr(providers, "claude_cli", lambda: ("claude", (2, 1, 354)))
    monkeypatch.setattr(hygieia, "hermes_version", lambda: "1.1.0")


@pytest.fixture
def home(tmp_path) -> Home:
    built = Home(tmp_path / "hermes")
    built.config({"model": {"default": "some-model", "provider": "some-provider"}})
    built.write("SOUL.md", "You are a careful assistant.\n")
    return built


@pytest.fixture
def hermes(monkeypatch) -> FakeHermes:
    fake = FakeHermes()
    monkeypatch.setattr(changes, "run_hermes", fake)
    monkeypatch.setattr(schedule, "run_hermes", fake)
    return fake


@pytest.fixture
def run(home, capsys, monkeypatch):
    """Run the CLI in-process. Returns (exit code, stdout, stderr)."""

    def call(*args, base=None):
        monkeypatch.setenv("HERMES_HOME", str(base or home.root))
        code = hygieia.main([str(arg) for arg in args])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return call


@pytest.fixture
def findings(run):
    """Audit and return {check: [finding, ...]}."""

    def call(*args, **kwargs):
        code, out, err = run("audit", "--json", *args, **kwargs)
        assert code == 0, err
        grouped = {}
        for item in json.loads(out)["findings"]:
            grouped.setdefault(item["check"], []).append(item)
        return grouped

    return call
