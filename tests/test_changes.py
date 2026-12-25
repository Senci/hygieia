import json
import os
import random
import shutil
import signal
import stat
import subprocess
import sys
import time

import pytest
from conftest import SKILL
from hyg import changes


@pytest.fixture
def apply(home, run, tmp_path):
    def call(*items, profile="default", yes=True, base=None):
        plan = tmp_path / "plan.json"
        plan.write_text(json.dumps({"profile": profile, "changes": list(items)}))
        return run("apply", plan, *(["--yes"] if yes else []), base=base)

    return call


def edit(old, new, file="SOUL.md"):
    return {"file": file, "old": old, "new": new, "reason": "because"}


def tune(key, old, new):
    return {"config": key, "old": old, "new": new, "reason": "because"}


def change_id(out):
    return out.split("Applied as ")[1].split(".")[0]


def test_preview_is_the_default(home, apply, hermes):
    before = home.files()
    code, out, _ = apply(edit("careful", "calm"), tune("agent.max_turns", None, 9), yes=False)
    assert code == 0 and "+You are a calm assistant." in out and "not set -> 9" in out
    assert home.files() == before and hermes.calls == []


def test_apply_and_roll_back_byte_for_byte(home, apply, run, hermes):
    config = home.write(
        "config.yaml",
        "# my notes\ncompression: {threshold: 0.5}\nmemory:\n    nudge_interval: 4 # odd\n",
    )
    soul = home.write("SOUL.md", "Line one.\r\nLine two.\n")
    originals = config.read_bytes(), soul.read_bytes()
    code, out, err = apply(
        edit("two", "2"),
        tune("compression.threshold", 0.5, 0.7),
        tune("skills.disabled", None, ["a", "\U0001f600"]),
        tune("memory.nudge_interval", 4, None),
    )
    assert code == 0, err
    assert soul.read_bytes() == b"Line one.\r\nLine 2.\n"
    data = home.read_config()
    assert data["compression"]["threshold"] == 0.7
    assert data["skills"]["disabled"] == ["a", "\U0001f600"]
    assert data["memory"] == {}

    undo = change_id(out)
    listed = run("rollback")[1]
    assert undo in listed and "SOUL.md: because" in listed and "New sessions use it" in out
    assert "Preview only" in run("rollback", undo)[1]
    assert b"Line 2" in soul.read_bytes()
    assert run("rollback", undo, "--yes")[0] == 0
    assert (config.read_bytes(), soul.read_bytes()) == originals
    assert "already rolled back" in run("rollback", undo, "--yes")[1]


def test_applying_twice_changes_nothing_more(home, apply, run, hermes):
    memory = home.write("memories/MEMORY.md", "E\n§\nE\n§\nF")
    plan = (
        edit("careful", "very careful"),  # the new text contains the old text
        edit("E\n§\nF", "F", "memories/MEMORY.md"),  # still matches after it was applied
        tune("agent.max_turns", None, 9),
    )
    code, out, err = apply(*plan)
    assert code == 0, err
    before, calls = home.files(), len(hermes.calls)
    assert "Already applied" in apply(*plan)[1]
    assert home.files() == before and len(hermes.calls) == calls
    assert memory.read_text(encoding="utf-8") == "E\n§\nF"
    run("rollback", change_id(out), "--yes")
    assert "Applied as" in apply(*plan)[1]  # possible again after an undo


def test_a_plan_never_deletes_the_entry_that_survived_it(home, apply):
    memory = home.write("memories/MEMORY.md", "E\n§\nE\n§\nF")
    plan = edit("E\n§\nF", "F", "memories/MEMORY.md")
    apply(plan)
    memory.write_text("E\n§\nF\n§\nnew", encoding="utf-8")
    assert "already ran" in apply(plan)[2]
    assert memory.read_text(encoding="utf-8") == "E\n§\nF\n§\nnew"


def test_a_plan_can_run_again_after_a_manual_revert(home, apply, hermes):
    original = (home.root / "SOUL.md").read_bytes()
    plan = edit("careful", "calm")
    apply(plan)
    (home.root / "SOUL.md").write_bytes(original)
    assert "Applied as" in apply(plan)[1]

    apply(tune("agent.max_turns", None, 9))
    home.config({"unrelated": 1})
    assert "Applied as" in apply(tune("agent.max_turns", None, 9))[1]


def test_removing_a_memory_entry_tidies_the_separators(home, apply):
    path = home.write("memories/MEMORY.md", "alpha fact\n§\nbeta fact\n§\ngamma fact")
    assert apply(edit("beta fact", "", "memories/MEMORY.md"))[0] == 0
    assert path.read_text(encoding="utf-8") == "alpha fact\n§\ngamma fact"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (edit("absent", "x"), "not found"),
        (edit("absent", ""), "not found"),  # a mistyped deletion is not "already done"
        (edit("a", "x"), "occurs"),
        (edit("", "x"), "must not be empty"),
        (edit("careful", "\ud800"), "cannot be saved"),
        (edit("x", "y", "../outside.md"), "can be edited"),
        (edit("x", "y", ".env"), "can be edited"),
        (edit("x", "y", "memories/USER.md"), "no such file"),
        ({"file": "SOUL.md", "old": "x", "new": "y"}, "reason"),
        ({**edit("careful", "x"), "reason": "half an emoji \ud83d"}, "one line of text"),
        ("text", "needs file"),
        (tune("agent.max_turns", 5, 9), "is not set now, but the plan expects 5"),
        (tune("agent.max_turns", None, {"a": 1}), "must be a number"),
    ],
)
def test_unsafe_changes_are_refused(home, apply, hermes, change, reason):
    before = home.files()
    code, _, err = apply(change)
    assert code == 1 and reason in err and "change 1" in err
    assert home.files() == before and hermes.calls == []


@pytest.mark.parametrize(
    "key",
    [
        "approvals.mode",
        "security.redact_secrets",
        "gateway.allow_all_users",
        "delegation.subagent_auto_approve",
        "skills.inline_shell",
        "skills.external_dirs",
        "quick_commands.x.command",
        "model",
        "model.base_url",
        "model.api_key",
        "auxiliary.vision.base_url",
        "auxiliary.approval.model",
        "curator.prune_builtins",
        "terminal.timeout",
        "memory.write_approval",
        "compression.model_thresholds.claude-opus-5.6",
        "fallback_providers.0.model",
        "OPENAI_API_KEY",
    ],
)
def test_only_tuning_settings_can_be_changed(home, apply, hermes, key):
    assert "not a setting Hygieia tunes" in apply(tune(key, None, "x"))[2]
    assert hermes.calls == []


def test_one_bad_change_refuses_the_whole_plan(home, apply, hermes):
    before = home.files()
    assert apply(edit("careful", "calm"), edit("absent", "x"))[0] == 1
    assert home.files() == before


def test_managed_keys_are_refused(home, apply, hermes, tmp_path):
    (tmp_path / "managed").mkdir()
    (tmp_path / "managed" / "config.yaml").write_text("agent:\n  max_turns: 3\n")
    assert "managed" in apply(tune("agent.max_turns", None, 9))[2]


def test_memory_cannot_grow_past_its_limit(home, apply):
    home.write("memories/USER.md", "x" * 1300)
    assert "exceed the limit" in apply(edit("x" * 1300, "y" * 1400, "memories/USER.md"))[2]


@pytest.mark.skipif(os.name != "posix", reason="symlinks need privileges on Windows")
@pytest.mark.parametrize("name", ["SOUL.md", "config.yaml"])
def test_symlinks_are_not_followed(home, apply, run, hermes, tmp_path, name):
    change = edit("careful", "x") if name == "SOUL.md" else tune("agent.max_turns", None, 9)
    undo = change_id(apply(change)[1])
    outside = tmp_path / name
    outside.write_bytes((home.root / name).read_bytes())
    (home.root / name).unlink()
    (home.root / name).symlink_to(outside)
    before = outside.read_bytes()
    assert run("rollback", undo, "--yes")[0] == 1
    other = edit("x", "y") if name == "SOUL.md" else tune("agent.max_turns", 9, 10)
    assert "symlink" in apply(other)[2]
    assert outside.read_bytes() == before and (home.root / name).is_symlink()


def test_profiles_are_isolated(home, apply):
    home.write("SOUL.md", "coder soul", "coder")
    home.write("SOUL.md", "writer soul", "writer")
    assert apply(edit("coder", "new"), profile="coder")[0] == 0
    assert not (home.root / "hygieia").exists()
    assert (home.path("writer") / "SOUL.md").read_text() == "writer soul"
    code, _, err = apply(edit("writer", "x"), profile="writer", base=home.path("coder"))
    assert code == 1 and "not in scope" in err


def test_nothing_is_written_when_hermes_means_another_profile(home, apply, monkeypatch):
    calls = []

    def elsewhere(profile, *args):
        calls.append(args)
        return f"{home.root / 'other' / 'config.yaml'}\n"

    monkeypatch.setattr(changes, "run_hermes", elsewhere)
    before = home.files()
    code, _, err = apply(edit("careful", "calm"), tune("agent.max_turns", None, 9))
    assert code == 1 and "another directory" in err
    assert calls == [("config", "path")] and home.files() == before


def test_failure_undoes_earlier_steps(home, apply, run, hermes):
    config, soul = ((home.root / name).read_bytes() for name in ("config.yaml", "SOUL.md"))
    hermes.fail_on = "agent.reasoning_effort"
    code, _, err = apply(
        edit("careful", "calm"),
        tune("agent.max_turns", None, 1),
        tune("agent.reasoning_effort", None, "low"),
    )
    assert code == 1 and "changed nothing" in err
    assert (home.root / "SOUL.md").read_bytes() == soul
    assert (home.root / "config.yaml").read_bytes() == config
    assert "undone" in run("rollback")[1]


@pytest.mark.parametrize("value", ["none", "0.5"])
def test_value_stored_differently_is_undone(home, apply, hermes, value):
    before = (home.root / "config.yaml").read_bytes()
    assert "stored something else" in apply(tune("agent.reasoning_effort", None, value))[2]
    assert (home.root / "config.yaml").read_bytes() == before


def test_a_config_edit_by_another_session_is_never_undone(home, apply, hermes):
    hermes.side_effect = lambda data: data["model"].update(default="user-choice")
    err = apply(tune("agent.max_turns", None, 9))[2]
    assert "model.default changed too" in err and "Could not undo config.yaml" in err
    assert home.read_config()["model"]["default"] == "user-choice"


def test_a_setting_changed_after_the_preview_is_kept(home, apply, hermes, monkeypatch):
    real = changes.confirm_native_target

    def edited(profile):
        home.config({"agent": {"max_turns": 90}})
        real(profile)

    monkeypatch.setattr(changes, "confirm_native_target", edited)
    err = apply(tune("agent.max_turns", None, 9))[2]
    assert "changed in the meantime. This plan changed nothing" in err
    assert home.read_config() == {"agent": {"max_turns": 90}}


def test_a_literal_dotted_key_does_not_fake_success(home, apply, hermes, monkeypatch):
    home.config({"compression.threshold": 0.5})
    before = (home.root / "config.yaml").read_bytes()

    def flat(profile, action, key=None, value=None):  # like Hermes, updates the literal key
        path = profile.path / "config.yaml"
        if action == "path":
            return f"{path}\n"
        path.write_text(json.dumps({key: float(value)}))
        return ""

    monkeypatch.setattr(hermes, "config", flat)
    assert "stored something else" in apply(tune("compression.threshold", None, 0.6))[2]
    assert (home.root / "config.yaml").read_bytes() == before


def test_provider_is_refused_while_an_endpoint_is_set(home, apply, hermes):
    home.config({"auxiliary": {"vision": {"provider": "a", "base_url": "https://a.example"}}})
    err = apply(tune("auxiliary.vision.provider", "a", "b"))[2]
    assert "auxiliary.vision.base_url" in err and hermes.calls == []


def test_edit_between_review_and_write_is_kept(home, apply, monkeypatch):
    home.write("memories/USER.md", "Likes tea.")
    real = changes.replace

    def race(path, text, expected):
        if path.name == "USER.md":
            path.write_text("written by a live session")
        real(path, text, expected)

    monkeypatch.setattr(changes, "replace", race)
    soul = (home.root / "SOUL.md").read_bytes()
    code, _, err = apply(edit("careful", "calm"), edit("tea", "coffee", "memories/USER.md"))
    assert code == 1 and "changed in the meantime. This plan changed nothing" in err
    assert (home.root / "memories/USER.md").read_text() == "written by a live session"
    assert (home.root / "SOUL.md").read_bytes() == soul


def test_crash_in_the_middle_can_be_rolled_back(home, apply, run, monkeypatch):
    home.write("memories/USER.md", "Likes tea.")
    original = (home.root / "SOUL.md").read_bytes()
    real = changes.replace

    def crash(path, text, expected):
        if path.name == "USER.md":
            raise SystemExit
        real(path, text, expected)

    with monkeypatch.context() as patch:
        patch.setattr(changes, "replace", crash)
        patch.setattr(changes, "restore", lambda *args: ["died"])  # no cleanup after a crash
        with pytest.raises(SystemExit):
            apply(edit("careful", "calm"), edit("tea", "coffee", "memories/USER.md"))
    assert (home.root / "SOUL.md").read_bytes() != original
    (record,) = (home.root / "hygieia" / "changes").iterdir()
    assert run("rollback", f"default-{record.name}", "--yes")[0] == 0
    assert (home.root / "SOUL.md").read_bytes() == original
    assert (home.root / "memories/USER.md").read_text() == "Likes tea."


def test_rollback_keeps_later_edits(home, apply, run):
    undo = change_id(apply(edit("careful", "calm"))[1])
    home.write("SOUL.md", "You are a calm assistant. And more.")
    code, _, err = run("rollback", undo, "--yes")
    assert code == 1 and "SOUL.md was edited since" in err
    assert "And more" in (home.root / "SOUL.md").read_text()


def test_rollback_preview_shows_what_returns_but_no_other_config(home, apply, run, hermes):
    home.config({"agent": {"max_turns": 5}, "model": {"api_key": "abcdefgh1234"}})
    undo = change_id(apply(edit("careful", "calm"), tune("agent.max_turns", 5, 9))[1])
    out = run("rollback", undo)[1]
    assert "+You are a careful assistant." in out and "config agent.max_turns: 9 -> 5" in out
    assert "abcdefgh1234" not in out


def test_a_damaged_backup_is_not_restored(home, apply, run):
    undo = change_id(apply(edit("careful", "calm"))[1])
    (backup,) = (home.root / "hygieia" / "changes").glob("*/SOUL.md")
    backup.write_text("")
    assert "could not restore SOUL.md" in run("rollback", undo, "--yes")[2]
    assert (home.root / "SOUL.md").read_text() == "You are a calm assistant.\n"


def test_a_cloned_profile_does_not_catch_the_rollback(home, apply, run):
    home.write("SOUL.md", "coder soul", "coder")
    undo = change_id(apply(edit("coder", "new"), profile="coder")[1])
    shutil.copytree(home.path("coder"), home.path("alpha"))  # sorts before coder
    assert run("rollback", undo, "--yes")[0] == 0
    assert (home.path("coder") / "SOUL.md").read_text() == "coder soul"
    assert (home.path("alpha") / "SOUL.md").read_text() == "new soul"


def test_stacked_changes_undo_newest_first(home, apply, run):
    original = (home.root / "SOUL.md").read_bytes()
    first = change_id(apply(edit("careful", "calm"))[1])
    second = change_id(apply(edit("calm", "quiet"))[1])
    listed = run("rollback")[1]
    assert listed.index(second) < listed.index(first)
    assert f"Undo {second} first" in run("rollback", first, "--yes")[2]
    assert run("rollback", second, "--yes")[0] == run("rollback", first, "--yes")[0] == 0
    assert (home.root / "SOUL.md").read_bytes() == original


def test_damaged_record_does_not_block_the_others(home, apply, run):
    undo = change_id(apply(edit("careful", "calm"))[1])
    for name, text in (("a", "{}"), ("b", ""), ("c", "[1]")):
        home.write(f"hygieia/changes/{name}/change.json", text)
    assert run("rollback")[1].count("damaged") == 3
    assert "record is damaged" in run("rollback", "default-a", "--yes")[2]
    assert run("rollback", undo, "--yes")[0] == 0


def test_files_that_are_not_utf8_are_refused(home, apply):
    (home.root / "SOUL.md").write_bytes(b"caf\xe9 nice")
    assert "not valid UTF-8" in apply(edit("nice", "x"))[2]


def test_unknown_rollback_and_unreadable_plan(run, tmp_path):
    assert run("rollback", "nope", "--yes")[0] == 1
    assert run("apply", tmp_path / "absent.json")[0] == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_backups_are_private_and_modes_survive(home, apply):
    soul = home.root / "SOUL.md"
    soul.chmod(0o640)
    apply(edit("careful", "calm"))
    assert stat.S_IMODE(soul.stat().st_mode) == 0o640
    for path in (home.root / "hygieia").rglob("*"):
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path


def test_plans_must_be_utf8(home, run, tmp_path):
    plan = tmp_path / "plan.json"
    text = json.dumps(
        {"profile": "default", "changes": [edit("careful", "müde")]}, ensure_ascii=False
    )
    plan.write_bytes(text.encode("latin-1"))
    assert "UTF-8" in run("apply", plan, "--yes")[2]
    plan.write_bytes(text.encode("utf-8-sig"))
    assert run("apply", plan, "--yes")[0] == 0
    assert "müde" in (home.root / "SOUL.md").read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals and scripts")
@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_a_timeout_during_apply_undoes_it(home, tmp_path, number):
    """The terminal tool stops slow commands with SIGTERM."""
    fake = tmp_path / "bin" / "hermes"
    fake.parent.mkdir()
    config = home.root / "config.yaml"
    fake.write_text(
        f'#!/bin/sh\n[ "$4" = path ] && echo "{config}" && exit\n'
        f"echo 'agent: {{max_turns: 9}}' >> '{config}'\ntouch '{tmp_path}/started'\nsleep 30\n"
    )
    fake.chmod(0o755)
    config.write_text("model: x\n")
    plan = tmp_path / "plan.json"
    changes_ = [edit("careful", "calm"), tune("agent.max_turns", None, 9)]
    plan.write_text(json.dumps({"profile": "default", "changes": changes_}))
    env = {**os.environ, "HERMES_HOME": str(home.root), "PATH": f"{fake.parent}:/usr/bin:/bin"}
    script = str(SKILL / "scripts" / "hygieia.py")
    process = subprocess.Popen([sys.executable, script, "apply", str(plan), "--yes"], env=env)
    while not (tmp_path / "started").exists():
        time.sleep(0.05)
    process.send_signal(number)
    assert process.wait(timeout=20) != 0
    assert config.read_text() == "model: x\n"
    assert "careful" in (home.root / "SOUL.md").read_text()
    (record,) = (home.root / "hygieia" / "changes").glob("*/change.json")
    assert json.loads(record.read_text())["status"] == "undone"


def test_windows_line_endings_are_kept(home, apply):
    soul = home.write("SOUL.md", "One.\r\nTwo.\r\nThree.\r\n")
    memory = home.write("memories/MEMORY.md", "a fact\r\n§\r\nb fact\r\n§\r\nc fact")
    code, _, err = apply(
        edit("One.\nTwo.", "1.\n2."), edit("b fact", "", "memories/MEMORY.md"), yes=True
    )
    assert code == 0, err
    assert soul.read_bytes() == b"1.\r\n2.\r\nThree.\r\n"
    assert memory.read_bytes().decode() == "a fact\r\n§\r\nc fact"


def test_all_problems_of_a_plan_are_listed(home, apply, hermes):
    err = apply(edit("absent", "x"), edit("careful", "calm"), tune("model", None, "x"))[2]
    assert "change 1" in err and "change 3" in err and "change 2" not in err


def test_preview_shows_what_a_change_saves(home, apply):
    home.write("memories/USER.md", "Likes tea.\n§\nHas a cat.")
    out = apply(edit("Likes tea.", "", "memories/USER.md"), yes=False)[1]
    assert "size   memories/USER.md: 23 -> 10 of 1,375 characters" in out


def test_random_edits_change_only_the_edit_and_roll_back_exactly(home, apply, run):
    pick = random.Random(7)
    parts = [
        "a",
        "rule",
        "§",
        "\n",
        "\r\n",
        "\n§\n",
        "\r\n§\r\n",
        " ",
        "ü",
        "\U0001f600",
        "- x",
        "\u2028",
    ]
    applied = 0
    for _ in range(150):
        name = pick.choice(["SOUL.md", "memories/MEMORY.md"])
        text = "".join(pick.choices(parts, k=pick.randint(1, 25)))
        start = pick.randrange(len(text))
        old = text[start : start + pick.randint(1, 12)]
        new = "".join(pick.choices(parts, k=pick.randint(0, 4)))
        path = home.write(name, text)
        out = apply(edit(old, new, name))[1]
        after = path.read_bytes().decode()
        if "Applied as" not in out:
            assert after == text
            continue
        applied += 1
        wanted = text.replace(changes.like(text, old), changes.like(text, new))
        if name == "SOUL.md":
            assert after == wanted
        else:  # separators and the space around entries are tidied, words never change
            assert "".join(after.replace("§", "").split()) == "".join(
                wanted.replace("§", "").split()
            )
        assert run("rollback", change_id(out), "--yes")[0] == 0
        assert path.read_bytes().decode() == text
        shutil.rmtree(home.root / "hygieia")
    assert applied > 50
