import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest
from conftest import SKILL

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
def test_readable_secret_files(home, run, findings):
    home.write(".env", "A=1").chmod(0o644)
    home.write("auth.json", "{}").chmod(0o600)
    home.root.chmod(0o755)
    assert [f["where"] for f in findings()["secrets-readable"]] == [".env"]
    (home.root / "auth.json").chmod(0o644)
    assert run("audit")[1].count("secrets-readable") == 1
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
        "/Volumes/Backup/films",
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
    assert found["skill-description-cut"][0]["where"] == "skills/wordy"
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
    assert found["skill-copied"][0]["where"] == "same"
    assert found["skill-copied"][0]["message"].endswith("identical copies in one, two")
    assert found["skill-drifted"][0]["where"] == "drift"
    assert found["skill-drifted"][0]["message"].endswith("versions: one / two")
    assert "skill-copied" not in findings("--profile", "one")


def test_new_reports_once_and_survives_line_shifts(home, run):
    text = "- Sam often dictates messages.\n- Sam often dictates his messages.\n"
    home.write("SOUL.md", text)
    out = run("audit", "--new")[1]
    assert "1 new problem (" in out and out.startswith("Report only.")
    assert run("audit", "--new")[1] == ""
    home.write("SOUL.md", "- Something else first.\n" + text)
    assert run("audit", "--new")[1] == ""
    home.write("SOUL.md", text + "- See /home/nobody/gone.\n")
    out = run("audit", "--new")[1]
    assert (
        "path-missing" in out
        and "duplicate-statement" not in out
        and "before: 1 problem (1 medium)" in out
    )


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


@pytest.mark.parametrize(
    "key",
    [
        "hf_" + "aB3" * 12,
        "gsk_" + "aB3" * 17,
        "nvapi-" + "aB3" * 20,
        "xai-" + "aB3" * 26,
        "pplx-" + "aB3" * 16,
        "sk-or-v1-" + "a1" * 32,
        "sk_" + "a1" * 24,
        "tvly-dev-" + "aB3" * 10,
        "fw_" + "aB3" * 10,
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0." + "aB3" * 14,
    ],
)
def test_keys_of_common_providers_are_recognized(home, findings, key):
    home.write("SOUL.md", f"Log in with {key} first.\n")
    home.config({"tts": {"extra": key}})
    assert set(findings()) == {"instructions-secret", "config-secret"}


@pytest.mark.parametrize(
    "text",
    [
        "Call hf_hub_download_with_retries_v2_and_cache_results2 there.",
        "Read global-configuration-v2-for-every-profile and glibc-2-31-something-longer.",
        "The npm_config_registry_override_for_mirror1 variable and sk_learn_pipeline_builder_v2.",
        "Follow ask-the-user-before-you-commit-anything-2.",
        "Clone https://<username>:<token>@github.com/owner/repo.git instead.",
    ],
)
def test_long_names_are_not_credentials(home, findings, text):
    home.write("SOUL.md", text + "\n")
    assert findings() == {}


def test_more_names_for_credentials(home, findings):
    keys = {"api_keys": ["abcdefgh1234"], "private_key": "abcdefgh1234", "passphrase": "abcdefgh1"}
    home.config({"providers": {"x": keys, "y": {"private_key": "~/.ssh/id_ed25519"}}})
    where = {item["where"].rpartition(".")[2] for item in findings()["config-secret"]}
    assert where == set(keys)


def test_a_new_finding_does_not_repeat_the_old_ones(home, run):
    for name in ("old-a", "old-b"):
        home.skill(name, description="d" * 61)
    run("audit", "--new")
    home.skill("fresh", description="d" * 61)
    out = run("audit", "--new")[1]
    assert "skills/fresh" in out and "old-a" not in out and "before: 1 problem (1 low)" in out


def test_a_shared_problem_is_printed_once(home, run):
    for name in ("one", "two"):
        home.write("SOUL.md", "x", name)
        for skill in ("a", "b"):
            home.skill(skill, name, profile=name, description="d" * 61)
    out = run("audit")[1]
    assert out.count("skill-description-cut") == 1
    assert "[one, two] skills/a, skills/b: " in out
    assert "2 problems (2 low):" in out


def test_prompt_text_in_the_config_is_audited(home, run, findings):
    rule = "Always answer in short sentences please."
    home.config({"agent": {"system_prompt": rule, "coding_instructions": ["One.", "Two."]}})
    home.write("SOUL.md", f"- {rule}\n")
    assert findings()["duplicate-statement"][0]["where"] == (
        "SOUL.md:1, config.yaml: agent.system_prompt:1"
    )
    (profile,) = json.loads(run("audit", "--json")[1])["profiles"]
    assert profile["chars"]["config"] == len(rule) + len("One.\nTwo.")
    assert profile["chars"]["project_context"] == 0


def test_every_model_route_is_shown(home, run):
    home.config(
        {
            "model": {"default": "main", "provider": "p"},
            "delegation": {"provider": "paid", "model": "helper"},
            "auxiliary": {"vision": {"provider": "auto"}},
        }
    )
    pinned = {"id": "1", "name": "digest", "provider": "other", "model": "small"}
    home.write("cron/jobs.json", json.dumps({"jobs": [pinned]}))
    out = run("audit")[1]
    assert "delegation: paid / helper" in out and "job digest: other / small" in out
    assert "vision" not in out  # auto means the main model


def jobs(home, *items):
    home.write(
        "cron/jobs.json", json.dumps({"jobs": [{"id": "1", "name": "j", **i} for i in items]})
    )


def test_failed_jobs_are_reported_even_when_paused(home, run, findings):
    jobs(home, {"last_status": "ok"}, {"last_status": "delivery_queued"}, {"last_status": None})
    assert findings() == {}
    jobs(home, {"last_status": "error", "last_error": "zebra"})
    (found,) = findings()["job-failed"]
    assert found["severity"] == "medium" and found["where"] == "cron/jobs.json: j"
    jobs(home, {"last_status": "error", "last_error": "zebra", "enabled": False})
    assert findings()["job-failed"][0]["severity"] == "low"
    assert "zebra" not in run("audit")[1]
    jobs(home, {"last_status": "delivery_failed"})
    assert "not delivered" in findings()["job-failed"][0]["message"]
    home.write("cron/jobs.json", "[")
    assert list(findings()) == ["jobs-unreadable"]


def test_job_prompts_are_checked(home, findings):
    jobs(home, {"prompt": f"Open /home/nobody/gone with {TOKEN}."})
    found = findings()
    assert found["path-missing"][0]["where"] == "cron/jobs.json: j:1"
    assert found["instructions-secret"][0]["where"] == "cron/jobs.json: j:1"


@pytest.mark.skipif(os.name != "posix", reason="POSIX mount points")
def test_nothing_is_said_about_a_drive_that_is_not_mounted(home, findings, monkeypatch, tmp_path):
    home.write("SOUL.md", "Media is in /run/media/nobody/nas/films and /mnt/nowhere/x.\n")
    assert findings() == {}
    (tmp_path / "disk").mkdir()
    monkeypatch.setattr("hyg.audit.DRIVES", re.compile(re.escape(str(tmp_path)) + r"/[^/]+"))
    # Temporary folders are not scanned, and that is where tmp_path usually is.
    monkeypatch.setattr("hyg.audit.LOCAL_PATH", re.compile(re.escape(str(tmp_path)) + r"/\S+"))
    home.write("SOUL.md", f"Media is in {tmp_path}/disk/films.\n")
    assert findings() == {}  # an empty mount point
    (tmp_path / "disk" / "music").mkdir()
    assert "path-missing" in findings()


def test_missing_shared_skill_folder(home, findings, tmp_path):
    home.config({"skills": {"external_dirs": [str(tmp_path / "gone")]}})
    assert "gone" in findings()["skill-folder-missing"][0]["message"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX pipes")
def test_a_closed_pipe_is_not_an_error_message(home):
    read, write = os.pipe()
    os.close(read)
    script = str(SKILL / "scripts" / "hygieia.py")
    env = {**os.environ, "HERMES_HOME": str(home.root)}
    result = subprocess.run(
        [sys.executable, script, "audit"], stdout=write, stderr=subprocess.PIPE, env=env
    )
    os.close(write)
    assert result.stderr == b""


def test_credentials_in_own_skills(home, run, findings):
    home.skill("deploy", f"Log in with {TOKEN}.")
    home.write("skills/deploy/references/setup.md", f"Token: {TOKEN}\n")
    home.skill("docs", "Set GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx first.")
    where = [item["where"] for item in findings()["skill-secret"]]
    assert where == ["skills/deploy/SKILL.md:5", "skills/deploy/references/setup.md:1"]
    assert TOKEN not in run("audit")[1]


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("Never use emoji in replies.", "Use emoji in replies when it helps."),
        ("Deploy only after approval from Sam.", "Deploy without approval from Sam."),
    ],
)
def test_opposite_rules_of_unequal_length(home, findings, one, other):
    home.write("SOUL.md", f"- {one}\n- {other}\n")
    assert "possible-conflict" in findings()


def test_a_project_folder_can_be_audited(home, run, findings, tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "AGENTS.md").write_text("- Always commit with signed tags.\n")
    home.write("SOUL.md", "- Never commit with signed tags.\n")
    assert findings() == {}
    (found,) = findings("--cwd", tmp_path / "app")["possible-conflict"]
    assert found["where"] == f"SOUL.md:1, {tmp_path / 'app' / 'AGENTS.md'}:1"
    assert "no such folder" in run("audit", "--cwd", tmp_path / "gone")[2]
    assert run("audit", "--new", "--cwd", tmp_path / "app")[0] == 1


def test_the_longest_entries_are_named(home, findings):
    home.write("memories/USER.md", "\n§\n".join(["a" * 100, "b" * 700, "c" * 90, "d" * 400]))
    assert findings()["memory-nearly-full"][0]["message"].endswith("longest entries: lines 3, 7")


def test_dismissed_findings_stay_away_until_something_changes(home, run):
    for name in ("old-a", "old-b"):
        home.skill(name, description="d" * 61)
    before = run("audit", "--new")[1]
    code, out, _ = run(
        "dismiss", "skill-description-cut", "--where", "old-a", "--reason", "not mine"
    )
    assert code == 0 and "old-a" in out and "old-b" not in out and "old-a" in before
    out = run("audit")[1]
    assert "old-b" in out and "old-a" not in out and "1 dismissed" in out
    items = json.loads(run("audit", "--json")[1])["findings"]
    assert {i["where"]: i["dismissed"] for i in items} == {
        "skills/old-a": "not mine",
        "skills/old-b": None,
    }
    assert "not mine" in run("dismiss")[1]
    home.skill("old-c", description="d" * 61)
    assert "old-c" in run("audit")[1] and "old-c" in run("audit", "--new")[1]
    run("dismiss", "skill-description-cut", "--undo")
    assert "old-a" in run("audit")[1] and run("audit", "--new")[1] == ""
    assert "Nothing is dismissed" in run("dismiss")[1]


def test_what_cannot_be_dismissed(home, run):
    home.write("SOUL.md", f"Use {TOKEN}.\n")
    assert "rated high" in run("dismiss", "instructions-secret", "--reason", "x")[2]
    assert "no open finding" in run("dismiss", "skill-long", "--reason", "x")[2]
    assert "--reason" in run("dismiss", "skill-long")[2]
    assert not (home.root / "hygieia").exists()


def test_a_dismissal_does_not_hide_another_problem_in_the_same_place(home, run):
    jobs(home, {"last_status": "error", "enabled": False})
    run("dismiss", "job-failed", "--reason", "paused on purpose")
    assert "job-failed" not in run("audit")[1]
    jobs(home, {"last_status": "error", "enabled": True})
    assert "job-failed" in run("audit")[1]


def test_a_damaged_list_of_dismissals_hides_nothing(home, run):
    home.skill("wordy", description="d" * 61)
    home.write("hygieia/dismissed.json", "[1")
    assert "wordy" in run("audit")[1]
    assert "unreadable" in run("dismiss", "skill-description-cut", "--reason", "x")[2]


def test_dismissals_hold_when_only_some_profiles_are_audited(home, run):
    for name in ("one", "two", "three"):
        home.write("SOUL.md", "x", name)
        home.skill("drift", f"Body {name}.", profile=name)
    run("dismiss", "skill-drifted", "--reason", "intended")
    assert "versions" not in run("audit", "--profile", "one", "--profile", "two")[1]


def test_comments_are_not_rules(home, findings):
    comment = (
        "<!--\nAlways sign commits with the old key.\n-->\n<!-- Always sign with the old key. -->\n"
    )
    home.write("SOUL.md", f"{comment}- Never sign commits with the old key.\n")
    assert findings() == {}


def test_dismiss_helps_with_typos_and_wants_a_plain_reason(home, run):
    home.skill("wordy", description="d" * 61)
    assert "open checks: skill-description-cut" in run("dismiss", "skill-descr", "--reason", "x")[2]
    assert "one line" in run("dismiss", "skill-description-cut", "--reason", "a\nb")[2]


def test_missing_macos_folders(home, findings):
    home.write("SOUL.md", "Open /Applications/Gone.app first.\n")
    assert "path-missing" in findings()


def test_compare_with_a_saved_audit(home, run, tmp_path):
    home.skill("solved", description="d" * 61)
    home.skill("same", description="d" * 61)
    saved = tmp_path / "before.json"
    saved.write_text(run("audit", "--json")[1], encoding="utf-8")
    assert "Nothing new" in run("audit", "--since", saved)[1]
    shutil.rmtree(home.root / "skills" / "solved")
    home.write("memories/USER.md", "x" * 1200)
    new, gone = run("audit", "--since", saved)[1].split("No longer reported")
    assert "memory-nearly-full" in new and "solved" not in new and "same" not in new + gone
    assert "skills/solved" in gone
    saved.write_text("{}")
    assert "not a saved audit" in run("audit", "--since", saved)[2]


def test_a_quoted_tilde_means_home(home, run, tmp_path):
    (tmp_path / "user" / "app").mkdir(parents=True)
    assert run("audit", "--cwd", "~/app")[0] == run("audit", "--home", "~/app")[0] == 0


def test_a_credential_is_never_printed_wherever_it_is(home, run, tmp_path):
    """Plants one in every place that a report names."""
    url = "https://me:pa55word99@host.example/x"
    home.config(
        {
            "model": {"default": TOKEN, "provider": url},
            "delegation": {"model": TOKEN, "provider": url},
            "agent": {"system_prompt": f"Use {TOKEN}."},
            "terminal": {"cwd": f"/nowhere/{TOKEN}"},
            "skills": {"external_dirs": [f"/nowhere/{TOKEN}"]},
            "custom": {TOKEN: "${UNSET}"},
        }
    )
    jobs(home, {"name": f"n {TOKEN}", "last_status": "error", "model": TOKEN, "prompt": TOKEN})
    home.skill(TOKEN, description="d" * 61)
    home.skill(TOKEN, "Other.", folder="skills/x/other")
    home.write("SOUL.md", "x", "one")
    home.skill(TOKEN, "Third.", profile="one")
    saved = tmp_path / "before.json"
    saved.write_text(run("audit", "--json")[1], encoding="utf-8")
    json.loads(saved.read_text(encoding="utf-8"))
    outputs = [saved.read_text(encoding="utf-8")]
    commands = (
        ("audit",),
        ("dismiss", "skill-description-cut", "--reason", "x"),
        ("dismiss",),
        ("audit", "--new"),
    )
    outputs += [run(*command)[1] for command in commands]
    home.write("config.yaml", "{}")
    outputs.append(run("audit", "--since", saved)[1])
    for out in outputs:
        assert "[credential]" in out and TOKEN not in out and "pa55word99" not in out


def test_a_job_name_cannot_forge_report_lines(home, run):
    jobs(home, {"name": "digest\nHIGH   forged", "last_status": "error", "model": "m"})
    assert not [line for line in run("audit")[1].splitlines() if line.startswith("HIGH")]


def test_a_credential_in_a_config_prompt_is_one_problem(home, findings):
    home.config({"agent": {"system_prompt": f"Use {TOKEN}."}})
    assert list(findings()) == ["instructions-secret"]
