"""Hygieia. This file must work without ruamel.yaml."""

import os
import sys
from pathlib import Path


def default_home() -> Path:
    if value := os.environ.get("HERMES_HOME", "").strip():
        return Path(value).expanduser()
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "hermes"
    return Path.home() / ".hermes"
