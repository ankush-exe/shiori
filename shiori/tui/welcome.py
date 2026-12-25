"""Keyboard-first welcome and settings screens for SHIORI."""

from __future__ import annotations

import tomllib
from rich.text import Text

from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from shiori.tui.preferences import config_path
from shiori.tui.terminal import resolve_background_mode


THEMES = {
    "Kanagawa Wave": {
        "fg": "#DCD7BA", "muted": "#727169", "accent": "#7E9CD8", "selected": "#2D4F67",
        "row": "#DCD7BA", "cursor": "#DCD7BA", "open": "#7E9CD8", "title": "#DCD7BA",
        "content": "#DCD7BA", "disabled": "#727169", "border": "#717C7C",
        "intro_fg": "#DCD7BA", "success": "#98BB6C", "warning": "#FFA066", "error": "#C34043",
        "scrollbar_idle": "ansi_default",
        "scrollbar": "#717C7C", "scrollbar_hover": "#7E9CD8", "scrollbar_active": "#98BB6C",
        "base_bg": "ansi_default", "status_bg": "ansi_default", "search_bg": "ansi_default",
        "inline_bg": "ansi_default", "editor_bg": "ansi_default", "overlay_bg": "ansi_default",
        "disabled_opacity": 1,
    },
    "Shiori Classic": {
        "fg": "#e4e6eb", "muted": "#858b98", "accent": "#d5a0b5", "selected": "#282c35",
        "row": "#c5c8d0", "cursor": "#f0e8ed", "open": "#e3b4c5", "title": "#f0e8ed",
        "content": "#d9dce3", "disabled": "#777e8b", "border": "#30343d",
        "intro_fg": "#eee8df", "success": "#98a88b", "warning": "#d5a0b5", "error": "#c48e9f",
        "scrollbar_idle": "#111318",
        "scrollbar": "#747b88", "scrollbar_hover": "#a0a6b1", "scrollbar_active": "#d5a0b5",
        "base_bg": "#111318", "status_bg": "#191c22", "search_bg": "#1a1d24",
        "inline_bg": "#20232b", "editor_bg": "transparent", "overlay_bg": "#111318",
        "disabled_opacity": 0.7,
    },
    "Dracula": {
        "fg": "#F8F8F2", "muted": "#9AA4C0", "accent": "#BD93F9", "selected": "#44475A",
        "row": "#F8F8F2", "cursor": "#F8F8F2", "open": "#8BE9FD", "title": "#BD93F9",
        "content": "#F8F8F2", "disabled": "#6272A4", "border": "#44475A",
        "intro_fg": "#F8F8F2", "success": "#50FA7B", "warning": "#FFB86C", "error": "#FF5555",
        "scrollbar_idle": "#343746", "scrollbar": "#6272A4", "scrollbar_hover": "#BD93F9", "scrollbar_active": "#50FA7B",
        "base_bg": "#282A36", "status_bg": "#343746", "search_bg": "#343746",
        "inline_bg": "#343746", "editor_bg": "#282A36", "overlay_bg": "#282A36",
        "disabled_opacity": 1,
    },
    "Nord": {
        "fg": "#D8DEE9", "muted": "#9EABBF", "accent": "#88C0D0", "selected": "#434C5E",
        "row": "#D8DEE9", "cursor": "#ECEFF4", "open": "#A3BE8C", "title": "#88C0D0",
        "content": "#D8DEE9", "disabled": "#616E88", "border": "#4C566A",
        "intro_fg": "#ECEFF4", "success": "#A3BE8C", "warning": "#EBCB8B", "error": "#BF616A",
        "scrollbar_idle": "#3B4252", "scrollbar": "#616E88", "scrollbar_hover": "#88C0D0", "scrollbar_active": "#A3BE8C",
        "base_bg": "#2E3440", "status_bg": "#3B4252", "search_bg": "#3B4252",
        "inline_bg": "#3B4252", "editor_bg": "#2E3440", "overlay_bg": "#2E3440",
        "disabled_opacity": 1,
    },
    "Catppuccin Mocha": {
        "fg": "#CDD6F4", "muted": "#9399B2", "accent": "#CBA6F7", "selected": "#45475A",
        "row": "#CDD6F4", "cursor": "#CDD6F4", "open": "#89B4FA", "title": "#CBA6F7",
        "content": "#CDD6F4", "disabled": "#6C7086", "border": "#45475A",
        "intro_fg": "#CDD6F4", "success": "#A6E3A1", "warning": "#F9E2AF", "error": "#F38BA8",
        "scrollbar_idle": "#313244", "scrollbar": "#6C7086", "scrollbar_hover": "#CBA6F7", "scrollbar_active": "#A6E3A1",
        "base_bg": "#1E1E2E", "status_bg": "#313244", "search_bg": "#313244",
        "inline_bg": "#313244", "editor_bg": "#1E1E2E", "overlay_bg": "#1E1E2E",
        "disabled_opacity": 1,
    },
    "Tokyo Night": {
        "fg": "#C0CAF5", "muted": "#8B93B5", "accent": "#7AA2F7", "selected": "#33467C",
        "row": "#C0CAF5", "cursor": "#C0CAF5", "open": "#7DCFFF", "title": "#7AA2F7",
        "content": "#C0CAF5", "disabled": "#565F89", "border": "#3B4261",
        "intro_fg": "#C0CAF5", "success": "#9ECE6A", "warning": "#E0AF68", "error": "#F7768E",
        "scrollbar_idle": "#24283B", "scrollbar": "#565F89", "scrollbar_hover": "#7AA2F7", "scrollbar_active": "#9ECE6A",
        "base_bg": "#1A1B26", "status_bg": "#24283B", "search_bg": "#24283B",
        "inline_bg": "#24283B", "editor_bg": "#1A1B26", "overlay_bg": "#1A1B26",
        "disabled_opacity": 1,
    },
    "Gruvbox Dark": {
        "fg": "#EBDBB2", "muted": "#BDAE93", "accent": "#FABD2F", "selected": "#504945",
        "row": "#EBDBB2", "cursor": "#FBF1C7", "open": "#8EC07C", "title": "#FABD2F",
        "content": "#EBDBB2", "disabled": "#928374", "border": "#504945",
        "intro_fg": "#FBF1C7", "success": "#B8BB26", "warning": "#FE8019", "error": "#FB4934",
        "scrollbar_idle": "#3C3836", "scrollbar": "#928374", "scrollbar_hover": "#FABD2F", "scrollbar_active": "#B8BB26",
        "base_bg": "#282828", "status_bg": "#3C3836", "search_bg": "#3C3836",
        "inline_bg": "#3C3836", "editor_bg": "#282828", "overlay_bg": "#282828",
        "disabled_opacity": 1,
    },
}
DEFAULT_THEME = "Shiori Classic"


def selected_theme() -> str:
    try:
        data = tomllib.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return DEFAULT_THEME
    ui = data.get("ui", {})
    name = ui.get("theme", DEFAULT_THEME) if isinstance(ui, dict) else DEFAULT_THEME
    return name if name in THEMES else DEFAULT_THEME


def editor_soft_wrap() -> bool:
    try:
        ui = tomllib.loads(config_path().read_text(encoding="utf-8")).get("ui", {})
    except (OSError, tomllib.TOMLDecodeError):
        return True
    value = ui.get("editor_soft_wrap", True) if isinstance(ui, dict) else True
    return value if isinstance(value, bool) else True


def editor_line_numbers() -> bool:
    try:
        ui = tomllib.loads(config_path().read_text(encoding="utf-8")).get("ui", {})
    except (OSError, tomllib.TOMLDecodeError):
        return False
    value = ui.get("editor_line_numbers", False) if isinstance(ui, dict) else False
    return value if isinstance(value, bool) else False


def kanagawa_background_mode() -> str:
    try:
        ui = tomllib.loads(config_path().read_text(encoding="utf-8")).get("ui", {})
    except (OSError, tomllib.TOMLDecodeError):
        return "auto"
    value = ui.get("kanagawa_background_mode", "auto") if isinstance(ui, dict) else "auto"
    return value if value in {"auto", "transparent", "solid"} else "auto"


def save_theme(name: str) -> None:
    """Update the UI theme while retaining unrelated existing TOML settings."""
    path = config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    ui = data.get("ui")
    if not isinstance(ui, dict):
        ui = {}
    ui["theme"] = name
    data["ui"] = ui
    lines = []
    for section, values in data.items():
        if isinstance(values, dict):
            lines.append(f"[{section}]")
            lines.extend(f'{key} = {str(value).lower() if isinstance(value, bool) else repr(value)}' for key, value in values.items())
            lines.append("")
        else:
            lines.append(f'{section} = {repr(values)}')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


class WelcomeScreen(Screen):
    BINDINGS = [
        Binding("up", "move(-1)", show=False), Binding("k", "move(-1)", show=False),
        Binding("down", "move(1)", show=False), Binding("j", "move(1)", show=False),
        Binding("enter", "choose", show=False),
        Binding("escape", "start", show=False),
        Binding("1", "select(0)", show=False), Binding("2", "select(1)", show=False),
        Binding("3", "select(2)", show=False), Binding("4", "select(3)", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.choice = 0
        self.logo_phase = 0
        self._transitioning = False
        self._logo_timer = None

    def compose(self):
        with Vertical(id="welcome-layout"):
            yield Static("栞", id="welcome-logo")
            yield Static("SHIORI", id="welcome-name")
            yield Static("Your thoughts. Never lost.", id="welcome-tagline")
            yield Static("", id="welcome-spacer")
            yield Static("", id="welcome-menu")
            yield Static("", id="welcome-support")
            yield Static("@ankush-exe", id="welcome-author")

    def on_mount(self) -> None:
        self.app.apply_theme(selected_theme())
        self.refresh_menu()
        if not self.app.no_animation:
            self._logo_timer = self.set_interval(0.09, self.reveal_logo)
        else:
            self.query_one("#welcome-logo").styles.color = THEMES[self.app.active_theme]["fg"]

    def on_resize(self, event) -> None:
        compact = event.size.height < 16
        self.query_one("#welcome-logo").styles.height = 3 if compact else 5
        self.query_one("#welcome-spacer").styles.height = 0 if compact else 2
        self.query_one("#welcome-menu").styles.height = 5 if compact else 6
        self.query_one("#welcome-support").display = not compact
        self.query_one("#welcome-tagline").display = event.size.height >= 12

    def reveal_logo(self) -> None:
        palette = THEMES[self.app.active_theme]
        shades = (
            ("#727169", "#9EAA7A", "#C8C88C", "#DCD7BA")
            if self.app.active_theme in {"Shiori Classic", "Kanagawa Wave"}
            else (palette["muted"], palette["accent"], palette["fg"], palette["fg"])
        )
        self.logo_phase += 1
        final = self.logo_phase >= len(shades)
        self.query_one("#welcome-logo").styles.color = THEMES[self.app.active_theme]["fg"] if final else shades[self.logo_phase - 1]
        if final:
            self._logo_timer.stop()

    def refresh_menu(self) -> None:
        items = ("Start", "Themes", "Editor", "Help")
        rendered = Text()
        accent = THEMES[self.app.active_theme]["accent"]
        for index, item in enumerate(items):
            if index:
                rendered.append("\n")
            rendered.append("› " if index == self.choice else "  ", style=f"bold {accent}" if index == self.choice else "")
            rendered.append(item, style=f"bold {accent}" if index == self.choice else "")
        self.query_one("#welcome-menu").update(rendered)
        self.query_one("#welcome-support").update("Enjoying SHIORI? Give it a star on GitHub.\ngithub.com/ankush-exe/shiori")
        self.query_one("#welcome-author").update("@ankush-exe")

    def action_move(self, delta: int) -> None:
        self.choice = (self.choice + delta) % 4
        self.refresh_menu()

    def action_select(self, index: int) -> None:
        self.choice = index
        self.refresh_menu()
        self.action_choose()

    def action_choose(self) -> None:
        if self.choice == 0:
            self.action_start()
        else:
            self.app.push_screen(InfoScreen(("Themes", "Editor", "Help")[self.choice - 1]))

    def action_start(self) -> None:
        """Leave the welcome screen through the same path as Start, once."""
        if self._transitioning or self.app.screen is not self:
            return
        self._transitioning = True
        if self._logo_timer is not None:
            self._logo_timer.stop()
            self._logo_timer = None
        self.app.prepare_welcome_transition()
        self.app.pop_screen()
        self.app.call_after_refresh(self._activate_explorer)

    def on_unmount(self) -> None:
        if self._logo_timer is not None:
            self._logo_timer.stop()
            self._logo_timer = None

    def _activate_explorer(self) -> None:
        self.app.run_worker(self.app.activate_explorer_from_welcome(), exclusive=True)


class InfoScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", show=False),
        Binding("up", "previous", show=False),
        Binding("down", "next", show=False),
        Binding("enter", "choose", show=False),
        Binding("w", "toggle_wrap", show=False),
        Binding("l", "toggle_line_numbers", show=False),
        Binding("b", "toggle_background_mode", show=False),
    ]

    def __init__(self, section: str) -> None:
        super().__init__()
        self.section = section
        self.theme_choice = list(THEMES).index(self.app.active_theme) if section == "Themes" else 0

    def compose(self):
        yield Static("", id="info-content")

    def on_mount(self) -> None:
        self.render_content()

    def render_content(self) -> None:
        if self.section == "Themes":
            names = list(THEMES)
            body = "\n".join(("› " if i == self.theme_choice else "  ") + name + ("  ✓" if self.app.active_theme == name else "") for i, name in enumerate(names))
            mode = self.app.background_mode
            if self.app.active_theme == "Kanagawa Wave":
                resolved = resolve_background_mode(mode, self.app.terminal_capabilities)
                background_status = f"\nBackground: {mode.title()} → {resolved.title()}"
            else:
                background_status = ""
            mode_key = " · b background mode" if self.app.active_theme == "Kanagawa Wave" else ""
            content = f"THEMES\n\n{body}{background_status}\n\n↑/↓ select · Enter apply{mode_key} · Esc back"
        elif self.section == "Editor":
            content = f"EDITOR\n\nSoft wrap: {'On' if editor_soft_wrap() else 'Off'}  (Enter/w)\nLine numbers: {'On' if editor_line_numbers() else 'Off'}  (l)\n\nEsc back"
        else:
            content = "HELP\n\n↑/↓ or j/k   Move selection\nEnter          Open / choose\nn              Create a new root note\ns              Create a subnote under the selected note\nEsc            Parent note or return to explorer\nTab            Switch explorer and editor\nShift+Tab      Focus note title\nCtrl+S         Save now\nr              Rename selected node\nd, then y      Delete selected node\n/              Search notes\nh/l            Collapse/parent or expand/child\ngg / G         First / last explorer row\nq              Quit\n\nEsc back"
        self.query_one("#info-content").update(content)

    def action_back(self) -> None:
        self.app.pop_screen()

    def action_previous(self) -> None:
        if self.section == "Themes":
            self.theme_choice = (self.theme_choice - 1) % len(THEMES)
            self.render_content()

    def action_next(self) -> None:
        if self.section == "Themes":
            self.theme_choice = (self.theme_choice + 1) % len(THEMES)
            self.render_content()

    def action_choose(self) -> None:
        if self.section == "Themes":
            name = list(THEMES)[self.theme_choice]
            self.app.apply_theme(name)
            for screen in self.app.screen_stack:
                if isinstance(screen, WelcomeScreen):
                    screen.refresh_menu()
                    screen.query_one("#welcome-logo").styles.color = THEMES[name]["fg"]
            try:
                save_theme(name)
            except OSError as error:
                self.app.notify(f"Theme applied for this session; settings could not be saved: {error}", severity="warning")
            self.render_content()
        elif self.section == "Editor":
            self.action_toggle_wrap()

    def action_toggle_wrap(self) -> None:
        if self.section == "Editor":
            self._toggle_editor_setting("editor_soft_wrap", "soft_wrap")

    def action_toggle_line_numbers(self) -> None:
        if self.section == "Editor":
            self._toggle_editor_setting("editor_line_numbers", "show_line_numbers")

    def action_toggle_background_mode(self) -> None:
        if self.section != "Themes" or self.app.active_theme != "Kanagawa Wave":
            return
        modes = ("auto", "transparent", "solid")
        current = self.app.background_mode
        mode = modes[(modes.index(current) + 1) % len(modes)]
        self.app.apply_background_mode(mode)
        try:
            save_ui_setting("kanagawa_background_mode", mode)
        except OSError as error:
            self.app.notify(f"Background mode changed for this session; it could not be saved: {error}", severity="warning")
        self.render_content()

    def _toggle_editor_setting(self, key: str, attribute: str) -> None:
        root = self.app.screen_stack[0]
        editor = root.query_one("#note-content")
        value = not bool(getattr(editor, attribute))
        setattr(editor, attribute, value)
        try:
            save_ui_setting(key, value)
        except OSError as error:
            self.app.notify(f"Setting changed for this session; it could not be saved: {error}", severity="warning")
        self.render_content()


def save_ui_setting(key: str, value: bool | str) -> None:
    path = config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    ui = data.get("ui")
    if not isinstance(ui, dict):
        ui = {}
    ui[key] = value
    data["ui"] = ui
    lines = []
    for section, values in data.items():
        if isinstance(values, dict):
            lines.append(f"[{section}]")
            lines.extend(f'{item} = {str(setting).lower() if isinstance(setting, bool) else repr(setting)}' for item, setting in values.items())
            lines.append("")
        else:
            lines.append(f'{section} = {repr(values)}')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
