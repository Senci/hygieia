import pytest
from hyg import providers

PLUGIN = "claude-subscription-directsdk-experimental"


def subscription(home, model="opus", **extra):
    home.config({"model": {"provider": PLUGIN, "default": model}, **extra})


def test_silent_without_claude(home, findings):
    home.write("SOUL.md", "Show your full reasoning in the reply.\n")
    assert findings() == {}


def test_healthy_subscription(home, findings):
    subscription(home, "claude-opus-5-6")
    home.write(".env", "CLAUDE_CODE_USE_BEDROCK=0\n")
    assert findings() == {}


def test_missing_cli(home, findings, monkeypatch):
    monkeypatch.setattr(providers, "claude_cli", lambda: (None, None))
    subscription(home)
    assert findings()["claude-cli-missing"][0]["severity"] == "high"


@pytest.mark.parametrize("model", ["claude-opus-5-6", "claude-sonnet-5.6[1m]"])
def test_cli_too_old_for_the_model(home, findings, monkeypatch, model):
    monkeypatch.setattr(providers, "claude_cli", lambda: ("claude", (2, 1, 300)))
    subscription(home, model)
    assert "2.1.354" in findings()["claude-cli-old"][0]["message"]


def test_alias_follows_the_cli_so_any_version_is_fine(home, findings, monkeypatch):
    monkeypatch.setattr(providers, "claude_cli", lambda: ("claude", (2, 1, 300)))
    subscription(home, "opus")
    assert findings() == {}


def test_environment_conflict_names_the_variable(home, findings):
    subscription(home)
    home.write(".env", "ANTHROPIC_BASE_URL=https://proxy.example\n")
    message = findings()["claude-env-conflict"][0]["message"]
    assert "ANTHROPIC_BASE_URL" in message and "proxy.example" not in message


def test_pool_strategy(home, findings):
    subscription(home, credential_pool_strategies={PLUGIN: "round_robin"})
    assert "claude-pool-strategy" in findings()


def test_anthropic_login_billing_note(home, findings):
    home.config({"fallback_providers": [{"provider": "anthropic", "model": "claude-opus-5-6"}]})
    assert "claude-billing" in findings()
    home.write(".env", "ANTHROPIC_API_KEY=x\n")
    assert findings() == {}


def test_prompting_guidance(home, findings):
    home.config({"model": {"provider": "openrouter", "default": "anthropic/claude-opus-5.6"}})
    home.write("SOUL.md", "Always show your full reasoning in the reply.\n" + "NEVER lie. " * 5)
    found = findings()
    assert found["claude-reasoning-request"][0]["where"] == "SOUL.md:1"
    assert "claude-emphasis" in found
