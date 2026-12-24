import json
import os
import time

import pytest

TOKEN = "sk-" + "a1B2" * 8


def test_healthy_home_has_no_findings(home, findings):
    home.skill("notes")
    assert findings() == {}


def test_audit_changes_nothing(home, run):
    home.config({"model": "claude-opus-5-6", "terminal": {"cwd": "/nowhere/at/all"}})
    home.write("memories/USER.md", "Likes tea in the morning.\n§\nLikes tea in the morning!")
    home.skill("a", "text " * 60)
    before = home.files()
    assert run("audit")[0] == run("audit", "--json")[0] == 0
    assert home.files() == before


def test_invalid_config_is_reported_not_fatal(home, findings):
    home.write("config.yaml", "model: [unclosed\n")
    assert findings()["config-invalid"][0]["severity"] == "high"


def test_managed_override_is_reported(home, findings, tmp_path):
    (tmp_path / "managed").mkdir()
    (tmp_path / "managed" / "config.yaml").write_text("model:\n  default: pinned\n")
    assert "model.default" in findings()["config-overridden"][0]["message"]


def test_plaintext_credentials_are_found_and_never_printed(home, run, findings):
    config = {
        "model": {"api_key": "abcdefgh1234"},
        "custom_providers": [{"name": "x", "api_key": "listed-secret"}],
        "auxiliary": {"vision": {"api_key": "${MY_KEY}"}},
        "compression": {"threshold_tokens": 100000},
    }
    home.config(config)
    home.write(".env", "MY_KEY=envsecret99\n")
    home.write("SOUL.md", f"Use {TOKEN} to log in.\n")
    found = findings()
    where = {item["where"] for item in found["config-secret"]}
    assert where == {"config.yaml: model.api_key", "config.yaml: custom_providers.0.api_key"}
    assert found["instructions-secret"][0]["where"] == "SOUL.md:1"
    for args in (("audit",), ("audit", "--json"), ("audit", "--new")):
        out = run(*args)[1]
        for secret in ("abcdefgh1234", "listed-secret", "envsecret99", TOKEN):
            assert secret not in out


def test_reports_do_not_quote_memory(home, run):
    home.write("memories/USER.md", "Has a rare illness, zebra.\n§\nHas a rare illness: zebra.")
    out = run("audit")[1] + run("audit", "--json")[1] + run("audit", "--new")[1]
    assert "duplicate-statement" in out and "zebra" not in out


def test_unset_variable(home, findings):
    home.config({"model": {"base_url": "${NOWHERE_SET}", "x": "${IN_ENV}"}})
    home.write(".env", "IN_ENV=0\n")
    assert [f["where"] for f in findings()["config-unset-variable"]] == [
        "config.yaml: model.base_url"
    ]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_readable_secret_files(home, findings):
    home.write(".env", "A=1").chmod(0o644)
    home.write("auth.json", "{}").chmod(0o600)
    home.root.chmod(0o755)
    assert [f["where"] for f in findings()["secrets-readable"]] == [".env"]
    home.root.chmod(0o700)  # others cannot enter the folder at all
    assert findings() == {}


def test_placeholder_keys_are_not_credentials(home, findings):
    for value in ("no-key-required", "lm-studio", "dummy-lm-api-key"):
        home.config({"model": {"api_key": value}})
        assert findings() == {}


def test_missing_paths_are_located_but_not_quoted(home, run, findings, tmp_path):
    (tmp_path / "user").mkdir()
    text = "Likes tea.\n§\nNot in ~ but in ~/. or ~/private/letters."
    home.write("memories/USER.md", text)
    (found,) = findings()["path-missing"]
    assert found["where"] == "memories/USER.md:3" and found["message"].startswith("path 2 ")
    assert "letters" not in run("audit")[1] + run("audit", "--json")[1] + run("audit", "--new")[1]


@pytest.mark.parametrize(
    "text",
    [
        "{real}.",
        "{real}/Application Support/x",
        "https://x.dev/home/a/b",
        "~/<name>/x",
        "/home/$USER/x",
        "/etc/*.conf",
        "/home/nobody/app.{{py,pyc}}",
        "the /home/feed route",
        "{real}/notes.py:12",
        "{real}/notes.py#top",
        "PYTHONPATH={real}:{real}/gone",
        "/home/nobody/journal/YYYY-MM-DD.md",
    ],
)
def test_text_that_names_no_missing_path(home, findings, tmp_path, text):
    (tmp_path / "Application Support" / "x").mkdir(parents=True)
    (tmp_path / "notes.py").touch()
    home.write("SOUL.md", f"Look at {text.format(real=tmp_path)} first.\n")
    assert findings() == {}


def test_long_and_ignored_instructions(home, findings, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "AGENTS.md").write_text("word " * 100)
    (project / "CLAUDE.md").write_text("different")
    home.config({"terminal": {"cwd": str(project)}, "context_file_max_chars": 200})
    found = findings()
    assert found["instructions-long"][0]["where"] == str(project / "AGENTS.md")
    assert found["context-ignored"][0]["where"] == str(project / "CLAUDE.md")
    (project / "CLAUDE.md").write_text("@AGENTS.md")
    assert "context-ignored" not in findings()


@pytest.mark.parametrize(
    ("size", "check"),
    [(1000, None), (1200, "memory-nearly-full"), (1400, "memory-over-limit")],
)
def test_memory_capacity(home, findings, size, check):
    home.write("memories/USER.md", "x" * size)
    assert list(findings()) == ([check] if check else [])


def test_custom_memory_limit_and_disabled_memory(home, findings):
    home.write("memories/USER.md", "x" * 1400)
    home.config({"memory": {"user_char_limit": 5000}})
    assert findings() == {}
    home.config({"memory": {"user_profile_enabled": False}})
    assert list(findings()) == ["memory-switched-off"]


def test_repeated_statements_form_one_group(home, findings):
    home.write(
        "memories/USER.md",
        "Sam often dictates his messages.\n§\nPrefers tea.\n§\nSam often dictates messages.",
    )
    home.write("SOUL.md", "- Sam often dictates messages.\n")
    (found,) = findings()["duplicate-statement"]
    assert found["where"] == "SOUL.md:1, memories/USER.md:1, memories/USER.md:5"


def test_opposite_statements_are_a_possible_conflict(home, findings):
    home.write("SOUL.md", "- Always commit with signed tags.\n- Never commit with signed tags.\n")
    found = findings()
    assert found["possible-conflict"][0]["where"] == "SOUL.md:1, SOUL.md:2"
    assert "duplicate-statement" not in found


def test_skill_problems(home, findings, tmp_path):
    shared = tmp_path / "shared"
    home.config({"skills": {"external_dirs": [str(shared)]}})
    body = " ".join(f"word{i}" for i in range(60))
    home.skill("twin-a", body)
    home.skill("twin-b", body)
    home.skill("shadow")
    home.skill("shadow", "Other.", folder=str(shared / "shadow"))
    home.skill("same", folder="skills/x/same")
    home.skill("same", "Other.", folder="skills/y/same")
    home.skill("wordy", description="d" * 61)
    home.write("skills/broken/SKILL.md", "no frontmatter")
    home.skill("linked", "See references/gone.md and references/here.md.")
    home.write("skills/linked/references/here.md", "x")
    home.skill("prose", "Put files in references/example.md.")  # ships no support files
    found = findings()
    assert found["skill-duplicate"][0]["where"] == "skills/twin-a, skills/twin-b"
    assert "only the first is used" in found["skill-shadowed"][0]["message"]
    assert found["skill-ambiguous"][0]["where"] == "skills/x/same, skills/y/same"
    assert found["skill-description-cut"][0]["message"].endswith("wordy")
    assert found["skill-invalid"][0]["where"] == "skills/broken"
    (link,) = found["skill-broken-link"]
    assert link["where"] == "skills/linked" and "references/gone.md" in link["message"]


def test_bundled_skills_are_not_nagged_about(home, findings):
    home.skill("stock", description="d" * 100)
    home.write("skills/.bundled_manifest", "stock:abc\n")
    assert findings() == {}


def test_copies_across_profiles(home, findings):
    for name in ("one", "two"):
        home.write("SOUL.md", "x", name)
        home.skill("same", profile=name)
        home.skill("drift", f"Body {name}.", profile=name)
    found = findings()
    assert found["skill-copied"][0]["where"] == "one, two"
    assert found["skill-copied"][0]["message"].endswith("identical copies: same")
    assert found["skill-drifted"][0]["message"].endswith("differ: drift")
    assert "skill-copied" not in findings("--profile", "one")


def test_new_reports_once_and_survives_line_shifts(home, run):
    text = "- Sam often dictates messages.\n- Sam often dictates his messages.\n"
    home.write("SOUL.md", text)
    out = run("audit", "--new")[1]
    assert "1 new findings" in out and out.startswith("Report only.")
    assert run("audit", "--new")[1] == ""
    home.write("SOUL.md", "- Something else first.\n" + text)
    assert run("audit", "--new")[1] == ""
    home.write("SOUL.md", text + "- See /home/nobody/gone.\n")
    out = run("audit", "--new")[1]
    assert "path-missing" in out and "duplicate-statement" not in out and "1 still open" in out


def test_new_announces_a_hermes_upgrade_once(home, run, monkeypatch):
    run("audit", "--new")
    monkeypatch.setattr("hygieia.hermes_version", lambda: "1.2.0")
    assert "from 1.1.0 to 1.2.0" in run("audit", "--new")[1]
    assert run("audit", "--new")[1] == ""
    monkeypatch.setattr("hygieia.hermes_version", lambda: None)  # unknown is not a change
    assert run("audit", "--new")[1] == ""


def test_overview_names_the_source_of_the_model(home, run):
    (profile,) = json.loads(run("audit", "--json")[1])["profiles"]
    assert (profile["model"], profile["model_from"]) == ("some-model", "user")
    assert profile["chars"]["soul"] == len("You are a careful assistant.")


def test_audit_of_another_home(home, run, tmp_path):
    assert "You are" not in run("audit", "--home", home.root, base=tmp_path)[1]
    assert run("audit", "--home", home.root, base=tmp_path)[0] == 0


def test_unknown_profile_and_missing_home(run, tmp_path):
    assert run("audit", "--profile", "nope")[0] == 1
    assert run("audit", base=tmp_path / "absent")[0] == 2


def test_malformed_files_never_crash_an_audit(home, run):
    home.write(
        "config.yaml",
        "model: [a]\nskills: hi\nmemory: 3\nauxiliary: [x]\nfallback_providers: {a: 1}\n"
        "terminal: null\ncredential_pool_strategies: x\n1: {2: x}\n",
    )
    (home.root / "SOUL.md").write_bytes(b"caf\xe9\n")
    home.write("skills/a/SKILL.md", "---\nname: [x]\ndescription: {a: 1}\n---\nhi")
    home.write("skills/b/SKILL.md", "")
    home.write("skills/.hub/lock.json", "[")
    assert run("audit")[0] == 0


def test_long_lines_are_matched_in_linear_time(home, run):
    lines = ("/home/" + "a" * 200_000 + "*", "sk-" + "-" * 200_000, "show " * 40_000)
    home.write("SOUL.md", "\n".join(lines))
    started = time.monotonic()
    assert run("audit")[0] == 0
    assert time.monotonic() - started < 5


def test_new_cannot_be_limited_to_a_profile(run):
    assert run("audit", "--new", "--profile", "default")[0] == 1


def test_yaml_is_read_the_way_hermes_reads_it(home, findings):
    home.write("config.yaml", "agent:\n  a: 1\n  a: 2\n")  # Hermes rejects duplicate keys
    assert "line 3" in findings()["config-invalid"][0]["message"]


def test_one_failing_check_does_not_hide_the_others(home, findings, monkeypatch):
    def broken(profile):
        raise RuntimeError("secret detail")

    monkeypatch.setattr("hygieia.PROVIDER_CHECKS", (broken,))
    home.write("memories/USER.md", "x" * 1400)
    found = findings()
    assert "memory-over-limit" in found
    assert found["check-failed"][0]["message"] == "could not finish (RuntimeError)"


@pytest.mark.parametrize(
    "text", ["a: 2026-02-30", "a: &x\n  b: *x", "- list", "skills:\n  disabled: {a: 1}"]
)
def test_odd_yaml_is_survived_everywhere(home, run, text):
    home.write("config.yaml", text)
    home.write("skills/odd/SKILL.md", f"---\n{text}\n---\nbody")
    code, out, _ = run("audit")
    assert code == 0 and "check-failed" not in out


@pytest.mark.parametrize(
    "config",
    [
        {"mcp_servers": {"x": {"args": ["--token", "ghp_" + "a1" * 18]}}},
        {"mcp_servers": {"x": {"headers": {"Authorization": "Bearer " + "a1" * 12}}}},
        {"aws": {"secret_access_key": "abcdefgh"}},
        {"model": {"base_url": "https://me:hunter22@example.com"}},
    ],
)
def test_credentials_in_unusual_places(home, findings, config):
    home.config(config)
    assert "config-secret" in findings()


def test_identical_copies_in_one_folder_are_not_ambiguous(home, findings):
    home.skill("same", folder="skills/x/same")
    home.skill("same", folder="skills/y/same")
    assert "skill-ambiguous" not in findings()


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_unreadable_files_are_reported(home, findings):
    home.write("SOUL.md", "x", "locked")
    home.write("memories/USER.md", "x").chmod(0)
    home.path("locked").chmod(0)
    try:
        found = findings()
    finally:
        home.path("locked").chmod(0o700)
    assert list(found) == ["unreadable"]
    where = {(item["profile"], item["where"]) for item in found["unreadable"]}
    assert where == {("locked", "."), ("default", "memories/USER.md")}


def test_many_statements_stay_fast(home, run):
    lines = [f"- w{i} x{i % 7} y{i % 11} z{i % 13} common rule text" for i in range(1500)]
    home.write("SOUL.md", "\n".join(lines))
    started = time.monotonic()
    assert run("audit")[0] == 0
    assert time.monotonic() - started < 15


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_linked_skills_are_not_copies(home, findings, tmp_path):
    shared = home.skill("shared", folder=str(tmp_path / "own" / "shared"))
    package = home.skill("package", folder=str(tmp_path / "usr" / "package"), description="d" * 90)
    package.chmod(0o444)
    for name in ("one", "two"):
        home.write("SOUL.md", "x", name)
        (home.path(name) / "skills").mkdir()
        for skill in (shared, package):
            (home.path(name) / "skills" / skill.parent.name).symlink_to(skill.parent)
    assert findings() == {}  # also no advice about a description the user cannot edit
