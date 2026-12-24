"""The skill must satisfy the Hermes and Agent Skills formats, and be portable."""

import re

from conftest import ROOT, SKILL
from hyg import schedule
from hyg.home import parse_yaml

TEXT = (SKILL / "SKILL.md").read_text(encoding="utf-8")
META = parse_yaml(TEXT.split("---\n")[1])


def published():
    for path in ROOT.rglob("*"):
        parts = path.relative_to(ROOT).parts
        if path.is_file() and not any(p in (".git", ".venv") or "cache" in p for p in parts):
            yield path


def test_frontmatter():
    assert META["name"] == SKILL.name
    assert len(META["description"]) <= 60 and META["description"].endswith(".")
    assert META["license"] == "MIT" and META["platforms"] == ["linux", "macos", "windows"]


def test_declared_settings_match_the_code():
    declared = {c["key"]: c["default"] for c in META["metadata"]["hermes"]["config"]}
    assert declared == {f"hygieia.{key}": value for key, value in schedule.DEFAULTS.items()}


def test_every_reference_exists_and_is_linked():
    linked = set(re.findall(r"references/[\w-]+\.md", TEXT))
    assert linked == {f"references/{path.name}" for path in (SKILL / "references").iterdir()}


def test_skill_stays_small():
    assert TEXT.count("\n") < 150


def test_no_machine_specific_paths():
    for path in published():
        if path.suffix == ".jpg":
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"/(home|Users)/(?!nobody|a\b|\$USER)\w+/", text), path


def test_skill_never_copies_the_environment():
    """Hermes blocks community skills that do, and a privacy-minded tool has no need to."""
    for path in (SKILL / "scripts").rglob("*.py"):
        assert not re.search(r"os\.environ\b(?!\.get\()", path.read_text(encoding="utf-8")), path


def test_readme_links_to_files_that_exist():
    links = re.findall(
        r"\]\((?!https?:)([^)#]+)\)", (ROOT / "README.md").read_text(encoding="utf-8")
    )
    assert "docs/assets/cover.jpg" in links and all((ROOT / link).is_file() for link in links)
