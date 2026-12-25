"""Persistent UI preferences stored in the user's TOML config file."""

from __future__ import annotations

import os
import platform
import sys
import tomllib
from pathlib import Path


def config_path() -> Path:
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / "shiori" / "config.toml"


def animation_enabled() -> bool:
    if os.environ.get("SHIORI_NO_ANIMATION", "").lower() in {"1", "true", "yes", "on"}:
        return False
    path = config_path()
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, tomllib.TOMLDecodeError):
        # A malformed preference must never prevent opening the workspace.
        return False
    ui = settings.get("ui", {})
    if not isinstance(ui, dict):
        return False
    value = ui.get("animation", True)
    return value if isinstance(value, bool) else False


def terminal_supports_animation() -> bool:
    term = os.environ.get("TERM", "")
    encoding = getattr(sys.stdout, "encoding", None) or ""
    return (
        sys.stdin.isatty()
        and sys.stdout.isatty()
        and term.lower() != "dumb"
        and (bool(term) or platform.system() == "Windows")
        and "utf" in encoding.lower()
    )
