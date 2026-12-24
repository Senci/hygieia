from pathlib import Path

from hyg.home import MEMORY, Profile, Source, discover, env_flags, merge


def names(home_path):
    return [profile.name for profile in discover(home_path)[1]]


def test_default_profile_sees_every_real_profile(home):
    home.write("SOUL.md", "x", "coder")
    home.write("logs/agent.log", "x", "leftover")  # no identity file
    home.write("SOUL.md", "x", ".deleted")
    assert names(home.root) == ["default", "coder"]


def test_named_profile_sees_only_itself(home):
    home.write("SOUL.md", "x", "coder")
    home.write("SOUL.md", "x", "writer")
    assert names(home.path("coder")) == ["coder"]


def test_managed_scope_wins_per_leaf(home, tmp_path):
    managed = tmp_path / "managed"
    managed.mkdir()
    (managed / "config.yaml").write_text("model:\n  default: pinned\n")
    profile = Profile("default", home.root)
    assert profile.config["model"] == {"default": "pinned", "provider": "some-provider"}
    assert profile.origin("model.default") == "managed"
    assert profile.origin("model.provider") == "user"
    assert profile.origin("memory.provider") == "default"


def test_named_profile_does_not_inherit_default_settings(home):
    home.config({"agent": {"max_turns": 5}})
    home.config({}, "coder")
    assert Profile("coder", home.path("coder")).get("agent.max_turns") is None


def test_empty_section_does_not_erase_a_mapping():
    assert merge({"a": {"b": 1}}, {"a": None}) == {"a": {"b": 1}}


def test_env_flags_keep_names_but_not_values(home):
    path = home.write(".env", "export KEY='s3cret'\nOFF=0\n# NOTE=x\nEMPTY=\n")
    assert env_flags(path) == {"KEY": True, "OFF": False, "EMPTY": False}


def test_memory_units_are_entries_with_line_numbers():
    source = Source(MEMORY, Path("x"), "one\nmore\n§\ntwo\n§\nthree")
    assert source.units() == [(1, "one\nmore"), (4, "two"), (6, "three")]


def test_markdown_units_join_wrapped_lines_and_skip_code():
    text = "# Title\n\n- first\n  wrapped\n- second\n\n```\ncode\n```\nlast\n"
    units = Source("SOUL.md", Path("x"), text).units()
    assert units == [(3, "first wrapped"), (5, "second"), (10, "last")]


def test_first_context_type_wins(home, tmp_path):
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    (project / "app").mkdir()
    for name in ("AGENTS.md", "CLAUDE.md", "app/AGENTS.md", "app/AGENTS.override.md"):
        (project / name).write_text(name)
    (project / "app" / "CLAUDE.md").write_text("claude")
    home.config({"terminal": {"cwd": str(project / "app")}})
    loaded, ignored = Profile("default", home.root).context
    assert loaded == [project / "AGENTS.md", project / "app" / "AGENTS.override.md"]
    assert ignored == [project / "app" / "CLAUDE.md"]
    (project / ".hermes.md").write_text("hermes")
    assert Profile("default", home.root).context[0] == [project / ".hermes.md"]


def test_skills_have_owner_and_tier_and_skip_disabled(home, tmp_path):
    shared = tmp_path / "shared"
    home.config({"skills": {"external_dirs": [str(shared)], "disabled": ["off"]}})
    for name in ("mine", "stock", "hubbed", "off"):
        home.skill(name)
    home.skill("nested", folder="skills/mine/references/nested")  # support file, not a skill
    home.skill("old", folder="skills/.archive/old")
    home.write("skills/.bundled_manifest", "stock:abc\n")
    home.write("skills/.hub/lock.json", '{"installed": {"hubbed": {}}}')
    home.skill("other", folder=str(shared / "other"))
    found = {s.name: (s.owner, s.tier) for s in Profile("default", home.root).skills}
    assert found == {
        "mine": ("user", 0),
        "stock": ("bundled", 0),
        "hubbed": ("hub", 0),
        "other": ("external", 1),
    }


def test_a_path_with_dots_still_means_that_profile(home):
    for name in ("coder", "writer"):
        home.write("SOUL.md", "x", name)
    active, profiles = discover(home.path("writer") / ".." / "coder")
    assert active.path == home.path("coder").resolve() and profiles == [active]


def test_an_external_folder_that_is_the_same_folder_counts_once(home, tmp_path):
    (home.root / "profiles").mkdir()
    alias = str(home.root / "profiles" / ".." / "skills")
    home.config({"skills": {"external_dirs": [str(tmp_path / "other"), alias]}})
    home.skill("one")
    home.skill("two", folder=str(tmp_path / "other" / "two"))
    found = [(skill.name, skill.tier) for skill in Profile("default", home.root).skills]
    assert found == [("one", 0), ("two", 1)]


def test_skills_for_another_platform_are_not_counted(home):
    home.write(
        "skills/other/SKILL.md", "---\nname: other\ndescription: x\nplatforms: [plan9]\n---\nx"
    )
    assert Profile("default", home.root).skills == []
