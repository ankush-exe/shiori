"""Terminal identification and conservative appearance capabilities.

Terminal identification does not tell us whether the terminal's window is
currently translucent or blurred. It only tells SHIORI whether its default
background colors are a reasonable surface to delegate to that terminal.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class TerminalCapabilities:
    name: str
    identified: bool
    terminal_default_backgrounds: bool
    opacity_configurable: bool = False
    blur_configurable: bool = False
    runtime_opacity_api: bool = False
    runtime_blur_api: bool = False
    opacity_reload_requirement: str = "terminal-owned configuration"
    blur_reload_requirement: str = "terminal-owned configuration"
    can_read_restore_opacity: bool = False
    can_read_restore_blur: bool = False

    @property
    def safe_temporary_opacity(self) -> bool:
        return self.runtime_opacity_api and self.can_read_restore_opacity

    @property
    def safe_temporary_blur(self) -> bool:
        return self.runtime_blur_api and self.can_read_restore_blur

    @property
    def safe_temporary_appearance(self) -> bool:
        return self.safe_temporary_opacity and self.safe_temporary_blur


_TERMINALS = {
    "ghostty": TerminalCapabilities(
        "Ghostty", True, True, opacity_configurable=True, blur_configurable=True,
        opacity_reload_requirement="full restart on macOS; otherwise terminal config reload",
        blur_reload_requirement="terminal config reload; SHIORI cannot request it",
    ),
    "kitty": TerminalCapabilities(
        "Kitty", True, True, opacity_configurable=True, blur_configurable=True,
        runtime_opacity_api=True,
        opacity_reload_requirement="runtime API requires dynamic_background_opacity and remote control",
        blur_reload_requirement="kitty.conf reload; no documented runtime blur API",
    ),
    "wezterm": TerminalCapabilities(
        "WezTerm", True, True, opacity_configurable=True, blur_configurable=True,
        runtime_opacity_api=True, runtime_blur_api=True,
        opacity_reload_requirement="per-window Lua override; requires user config integration",
        blur_reload_requirement="per-window Lua override; requires user config integration",
    ),
    "iterm.app": TerminalCapabilities(
        "iTerm2", True, True, opacity_configurable=True, blur_configurable=True,
        opacity_reload_requirement="profile setting managed by iTerm2",
        blur_reload_requirement="profile setting managed by iTerm2",
    ),
    "windows_terminal": TerminalCapabilities(
        "Windows Terminal", True, True, opacity_configurable=True,
        blur_configurable=True,
        opacity_reload_requirement="profile settings managed by Windows Terminal",
        blur_reload_requirement="profile settings managed by Windows Terminal",
    ),
    "apple_terminal": TerminalCapabilities("Terminal.app", True, True),
}


class TerminalDetector:
    """Identify terminals from their conventional environment markers."""

    @staticmethod
    def detect(environ: Mapping[str, str] | None = None) -> TerminalCapabilities:
        env = os.environ if environ is None else environ
        term_program = env.get("TERM_PROGRAM", "").strip().lower()
        term = env.get("TERM", "").strip().lower()

        if env.get("WT_SESSION"):
            return _TERMINALS["windows_terminal"]
        if env.get("KITTY_WINDOW_ID") or term_program == "kitty" or term == "xterm-kitty":
            return _TERMINALS["kitty"]
        if (
            env.get("GHOSTTY_RESOURCES_DIR")
            or term_program in {"ghostty", "ghostty-terminal"}
            or term == "xterm-ghostty"
        ):
            return _TERMINALS["ghostty"]
        if env.get("WEZTERM_PANE") or term_program in {"wezterm", "wezterm-gui"}:
            return _TERMINALS["wezterm"]
        if term_program in {"iterm.app", "iterm2"}:
            return _TERMINALS["iterm.app"]
        if term_program in {"apple_terminal", "apple terminal"}:
            return _TERMINALS["apple_terminal"]

        label = term_program or term or "Unknown terminal"
        return TerminalCapabilities(label, False, False)


def resolve_background_mode(mode: str, capabilities: TerminalCapabilities) -> str:
    """Resolve a preference to ``transparent`` or ``solid``."""
    if mode == "transparent":
        return "transparent"
    if mode == "solid":
        return "solid"
    return "transparent" if capabilities.terminal_default_backgrounds else "solid"
