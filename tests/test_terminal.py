from shiori.tui.terminal import TerminalDetector, resolve_background_mode


def test_detects_ghostty():
    capabilities = TerminalDetector.detect({"TERM_PROGRAM": "ghostty", "TERM": "xterm-ghostty"})
    assert capabilities.name == "Ghostty"
    assert capabilities.identified
    assert capabilities.terminal_default_backgrounds
    assert capabilities.opacity_configurable
    assert capabilities.blur_configurable
    assert not capabilities.safe_temporary_appearance


def test_detects_kitty_runtime_opacity_without_claiming_safe_restore():
    capabilities = TerminalDetector.detect({"KITTY_WINDOW_ID": "3", "TERM": "xterm-kitty"})
    assert capabilities.name == "Kitty"
    assert capabilities.runtime_opacity_api
    assert not capabilities.runtime_blur_api
    assert not capabilities.safe_temporary_appearance


def test_detects_wezterm():
    capabilities = TerminalDetector.detect({"TERM_PROGRAM": "WezTerm"})
    assert capabilities.name == "WezTerm"
    assert capabilities.runtime_opacity_api
    assert capabilities.runtime_blur_api
    assert not capabilities.safe_temporary_appearance


def test_detects_windows_terminal_before_generic_term():
    capabilities = TerminalDetector.detect({"WT_SESSION": "session", "TERM": "xterm-256color"})
    assert capabilities.name == "Windows Terminal"
    assert capabilities.terminal_default_backgrounds


def test_detects_iterm2_and_terminal_app():
    iterm = TerminalDetector.detect({"TERM_PROGRAM": "iTerm.app"})
    apple = TerminalDetector.detect({"TERM_PROGRAM": "Apple_Terminal"})
    assert iterm.name == "iTerm2"
    assert apple.name == "Terminal.app"
    assert iterm.opacity_reload_requirement == "profile setting managed by iTerm2"
    assert not iterm.can_read_restore_opacity
    assert not apple.safe_temporary_appearance


def test_unknown_terminal_auto_falls_back_to_solid():
    capabilities = TerminalDetector.detect({"TERM_PROGRAM": "ExampleTerm", "TERM": "example"})
    assert not capabilities.identified
    assert not capabilities.terminal_default_backgrounds
    assert resolve_background_mode("auto", capabilities) == "solid"
    assert resolve_background_mode("transparent", capabilities) == "transparent"
    assert resolve_background_mode("solid", capabilities) == "solid"


def test_known_terminal_auto_delegates_default_background():
    capabilities = TerminalDetector.detect({"TERM": "xterm-ghostty"})
    assert resolve_background_mode("auto", capabilities) == "transparent"


def test_runtime_apis_do_not_imply_safe_temporary_changes():
    kitty = TerminalDetector.detect({"KITTY_WINDOW_ID": "3"})
    wezterm = TerminalDetector.detect({"WEZTERM_PANE": "5"})
    assert kitty.runtime_opacity_api and not kitty.safe_temporary_appearance
    assert wezterm.runtime_opacity_api and not wezterm.safe_temporary_appearance
