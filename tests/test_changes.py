import json
import os
import stat

import pytest
from hyg import changes


@pytest.fixture
def apply(home, run, tmp_path):
    def call(*items, profile="default", yes=True, base=None):
        plan = tmp_path / "plan.json"
        plan.write_text(json.dumps({"profile": profile, "changes": list(items)}))
        return run("apply", plan, *(["--yes"] if yes else []), base=base)

    return call


def edit(old, new, file="SOUL.md"):
    return {"file": file, "old": old, "new": new, "reason": "test"}


def change_id(out):
    return out.split("Applied as ")[1].split(".")[0]


def test_preview_is_the_default(home, apply, hermes):
    before = home.files()
    code, out, _ = apply(edit("careful", "calm"), {"config": "agent.max_turns", "value": 9}, yes=0)
    assert code == 0 and "+You are a calm assistant." in out and "(default) -> 9" in out
    assert home.files() == before and hermes.calls == []


def test_apply_and_roll_back(home, apply, run, hermes):
    home.config({"compression": {"threshold": 0.5}, "agent": {"old_key": "x"}})
    original_config = home.read_config()
    soul = home.write("SOUL.md", "Line one.\r\nLine two.\n")
    code, out, _ = apply(
        edit("two", "2"),
        {"config": "compression.threshold", "value": 0.7},
        {"config": "skills.disabled", "value": ["a", "b"]},
        {"config": "agent.old_key", "unset": True},
    )
    assert code == 0
    assert soul.read_bytes() == b"Line one.\r\nLine 2.\n"
    assert home.read_config()["compression"]["threshold"] == 0.7
    assert home.read_config()["skills"]["disabled"] == ["a", "b"]
    assert home.read_config()["agent"] == {}

    undo = change_id(out)
    assert undo in run("rollback")[1]
    assert "Preview only" in run("rollback", undo)[1]
    assert b"Line 2" in soul.read_bytes()
    assert run("rollback", undo, "--yes")[0] == 0
    assert soul.read_bytes() == b"Line one.\r\nLine two.\n"
    restored = home.read_config()
    assert restored.pop("skills") == {}  # the CLI leaves an empty section behind
    assert restored == original_config
    assert "already rolled back" in run("rollback", undo, "--yes")[1]


def test_applying_twice_changes_nothing_more(home, apply, hermes):
    plan = (
        edit("careful", "very careful"),  # the new text contains the old text
        edit("You are", ""),
        {"config": "agent.max_turns", "value": 9},
    )
    assert apply(*plan)[0] == 0
    before, calls = home.files(), len(hermes.calls)
    code, out, _ = apply(*plan)
    assert code == 0 and "Nothing to do" in out
    assert home.files() == before and len(hermes.calls) == calls


def test_removing_a_memory_entry_tidies_the_separators(home, apply):
    path = home.write("memories/MEMORY.md", "alpha fact\n§\nbeta fact\n§\ngamma fact")
    assert apply(edit("beta fact", "", "memories/MEMORY.md"))[0] == 0
    assert path.read_text(encoding="utf-8") == "alpha fact\n§\ngamma fact"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (edit("absent", "x"), "not found"),
        (edit("a", "x"), "occurs"),
        (edit("", "x"), "must not be empty"),
        (edit("x", "y", "../outside.md"), "can be edited"),
        (edit("x", "y", ".env"), "can be edited"),
        (edit("x", "y", "memories/USER.md"), "no such file"),
        ({"file": "SOUL.md", "old": "x"}, "needs file"),
        ("text", "needs file"),
        ({"config": "approvals.mode", "value": "off"}, "yours to change"),
        ({"config": "model.api_key", "value": "x"}, "yours to change"),
        ({"config": "OPENAI_API_KEY", "value": "x"}, "dotted"),
        ({"config": "model", "value": "x"}, "is a section"),
        ({"config": "agent.x", "value": {"a": 1}}, "must be a number"),
        ({"config": "agent.reasoning_effort", "value": "none"}, "must be a number"),
        ({"config": "agent.x", "value": "--force"}, "must be a number"),
        ({"config": "agent.x", "unset": False}, "unset must be true"),
    ],
)
def test_unsafe_changes_are_refused(home, apply, hermes, change, reason):
    before = home.files()
    code, _, err = apply(change)
    assert code == 1 and reason in err and "change 1" in err
    assert home.files() == before and hermes.calls == []


def test_one_bad_change_refuses_the_whole_plan(home, apply, hermes):
    before = home.files()
    assert apply(edit("careful", "calm"), edit("absent", "x"))[0] == 1
    assert home.files() == before


def test_managed_keys_are_refused(home, apply, hermes, tmp_path):
    (tmp_path / "managed").mkdir()
    (tmp_path / "managed" / "config.yaml").write_text("agent:\n  max_turns: 3\n")
    assert "managed" in apply({"config": "agent.max_turns", "value": 9})[2]


def test_memory_cannot_grow_past_its_limit(home, apply):
    home.write("memories/USER.md", "x" * 1300)
    assert "exceed the limit" in apply(edit("x" * 1300, "y" * 1400, "memories/USER.md"))[2]


@pytest.mark.skipif(os.name != "posix", reason="symlinks need privileges on Windows")
def test_symlinks_are_not_followed(home, apply, tmp_path):
    outside = tmp_path / "dotfiles.md"
    outside.write_text("shared text")
    (home.root / "SOUL.md").unlink()
    (home.root / "SOUL.md").symlink_to(outside)
    assert "symlink" in apply(edit("shared", "x"))[2]
    assert outside.read_text() == "shared text"


def test_profiles_are_isolated(home, apply):
    home.write("SOUL.md", "coder soul", "coder")
    home.write("SOUL.md", "writer soul", "writer")
    assert apply(edit("coder", "new"), profile="coder")[0] == 0
    assert not (home.root / "hygieia").exists()
    assert (home.path("writer") / "SOUL.md").read_text() == "writer soul"
    code, _, err = apply(edit("writer", "x"), profile="writer", base=home.path("coder"))
    assert code == 1 and "not in scope" in err


def test_failure_undoes_earlier_steps(home, apply, run, hermes):
    before = home.read_config()
    soul = (home.root / "SOUL.md").read_bytes()
    hermes.fail_on = "agent.second"
    code, _, err = apply(
        edit("careful", "calm"),
        {"config": "agent.first", "value": 1},
        {"config": "agent.second", "value": 2},
    )
    assert code == 1 and "were undone" in err and "by hand" not in err
    assert (home.root / "SOUL.md").read_bytes() == soul
    after = home.read_config()
    assert after.pop("agent") == {} and after == before
    assert "undone" in run("rollback")[1]


def test_value_stored_differently_is_undone(home, apply, hermes, monkeypatch):
    monkeypatch.setattr(changes, "storable", lambda value: True)  # let "none" through
    home.config({"agent": {"level": "high"}})
    assert "did not store" in apply({"config": "agent.level", "value": "none"})[2]
    assert home.read_config() == {"agent": {"level": "high"}}


def test_edit_between_review_and_write_is_kept(home, apply, monkeypatch):
    real = changes.replace

    def race(path, text, expected):
        path.write_text("written by a live session")
        real(path, text, expected)

    monkeypatch.setattr(changes, "replace", race)
    code, _, err = apply(edit("careful", "calm"))
    assert code == 1 and "changed in the meantime" in err
    assert (home.root / "SOUL.md").read_text() == "written by a live session"


def test_rollback_keeps_later_edits(home, apply, run):
    undo = change_id(apply(edit("careful", "calm"))[1])
    home.write("SOUL.md", "You are a calm assistant. And more.")
    code, _, err = run("rollback", undo, "--yes")
    assert code == 1 and "edited since: SOUL.md" in err
    assert "And more" in (home.root / "SOUL.md").read_text()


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
