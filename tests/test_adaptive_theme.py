import asyncio

from shiori.tui.app import ShioriApp
from shiori.tui.terminal import TerminalDetector
from shiori.tui.welcome import (
    THEMES,
    InfoScreen,
    kanagawa_background_mode,
    save_theme,
    save_ui_setting,
    selected_theme,
)
from shiori.core.notes import create_note


def test_transparent_solid_and_classic_backgrounds(db):
    note = create_note("Selected", db=db)
    async def exercise():
        app = ShioriApp(database_path=db.path, no_animation=True)
        async with app.run_test(size=(90, 28)) as pilot:
            await app.refresh_explorer(focus_id=note.id)
            app.terminal_capabilities = TerminalDetector.detect({"TERM": "xterm-ghostty"})
            app.apply_theme("Kanagawa Wave")
            app.apply_background_mode("transparent")
            await pilot.pause()
            assert not app.has_class("kanagawa-solid")
            assert app.query_one("#panes").styles.background.ansi == -1

            app.apply_background_mode("solid")
            await pilot.pause()
            assert app.has_class("kanagawa-solid")
            assert app.query_one("#panes").styles.background.hex == "#1F1F28"
            assert app.query_one("#explorer").styles.background.hex == "#1F1F28"
            assert app.query_one("#note-content").styles.background.hex == "#1F1F28"
            assert app.row_widgets[note.id].styles.background.hex == "#2D4F67"
            app.query_one("#note-title").disabled = False
            assert app.query_one("#note-title").styles.color.hex == "#7E9CD8"

            app.apply_theme("Shiori Classic")
            await pilot.pause()
            assert not app.has_class("kanagawa-solid")
            assert app.query_one("#panes").styles.background.hex == "#111318"
            assert app.query_one("#note-title").styles.color.hex == "#F0E8ED"

    asyncio.run(exercise())


def test_auto_uses_solid_for_unknown_terminal(db, monkeypatch, tmp_path):
    config = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: config)
    for name in ("TERM_PROGRAM", "GHOSTTY_RESOURCES_DIR", "KITTY_WINDOW_ID", "WEZTERM_PANE", "WT_SESSION"):
        monkeypatch.delenv(name, raising=False)
    capabilities = TerminalDetector.detect({"TERM": "unknown-test-term"})
    monkeypatch.setattr("shiori.tui.app.TerminalDetector.detect", lambda: capabilities)
    save_ui_setting("kanagawa_background_mode", "auto")

    async def exercise():
        app = ShioriApp(database_path=db.path, no_animation=True)
        async with app.run_test(size=(90, 28)) as pilot:
            app.apply_theme("Kanagawa Wave")
            app.apply_background_mode("auto")
            await pilot.pause()
            assert app.has_class("kanagawa-solid")
            assert app.query_one("#panes").styles.background.hex == "#1F1F28"

    asyncio.run(exercise())


def test_background_mode_setting_persists(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: path)
    save_ui_setting("kanagawa_background_mode", "solid")
    assert kanagawa_background_mode() == "solid"


def test_themes_screen_is_compact_and_keeps_kanagawa_background_control(db, monkeypatch, tmp_path):
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    config = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: config)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(90, 28)) as pilot:
            await pilot.press("down", "enter")
            await pilot.pause()
            app.apply_theme("Kanagawa Wave")
            app.screen.render_content()
            assert isinstance(app.screen, InfoScreen)
            text = app.screen.query_one("#info-content").renderable
            rendered = str(text)
            assert "Kanagawa Wave" in rendered
            assert "Background: Auto → Transparent" in rendered
            assert "Opacity:" not in rendered
            assert "Temporary changes:" not in rendered
            assert len(rendered.splitlines()) <= 12
            await pilot.press("b")
            assert app.background_mode == "transparent"
            assert kanagawa_background_mode() == "transparent"

    asyncio.run(exercise())


def test_every_theme_updates_all_primary_surfaces_immediately(db, tmp_path, monkeypatch):
    note = create_note("Theme surface", "body", db=db)
    config = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: config)
    capabilities = TerminalDetector.detect({"TERM": "xterm-ghostty"})
    monkeypatch.setattr("shiori.tui.app.TerminalDetector.detect", lambda: capabilities)
    save_ui_setting("kanagawa_background_mode", "transparent")

    async def exercise():
        app = ShioriApp(
            database_path=db.path,
            initial_note_id=note.id,
            show_welcome=True,
            no_animation=True,
        )
        async with app.run_test(size=(100, 32)) as pilot:
            for name, palette in THEMES.items():
                app.apply_theme(name)
                await pilot.pause()
                root = app.screen_stack[0]
                assert app.active_theme == name
                assert app.screen.query_one("#welcome-name").styles.color.hex == palette["accent"].upper()
                assert root.query_one("#explorer-pane").styles.border_right[1].hex == palette["border"].upper()
                assert app.row_widgets[note.id].styles.background.hex == palette["selected"].upper()
                assert root.query_one("#editor-heading").styles.color.hex == palette["accent"].upper()
                assert root.query_one("#note-title").styles.color.hex == (
                    (palette["accent"] if name == "Kanagawa Wave" else palette["title"]).upper()
                )
                assert root.query_one("#key-hints").styles.color.hex == palette["muted"].upper()
                if name == "Kanagawa Wave":
                    assert root.query_one("#panes").styles.background.ansi == -1
                    assert root.query_one("#note-content").styles.background.ansi == -1
                    assert root.query_one("#search").styles.background.ansi == -1
                else:
                    assert root.query_one("#panes").styles.background.hex == palette["base_bg"].upper()
                    assert root.query_one("#key-hints").styles.background.hex == palette["status_bg"].upper()
                    if palette["editor_bg"] == "transparent":
                        assert root.query_one("#note-content").styles.background.a == 0
                    else:
                        assert root.query_one("#note-content").styles.background.hex == palette["editor_bg"].upper()
                if palette["search_bg"] == "ansi_default":
                    assert root.query_one("#search").styles.background.ansi == -1
                else:
                    assert root.query_one("#search").styles.background.hex == palette["search_bg"].upper()

    asyncio.run(exercise())


def test_new_theme_preference_persists_across_launches(db, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: config)
    save_theme("Catppuccin Mocha")
    assert selected_theme() == "Catppuccin Mocha"

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)):
            assert app.active_theme == "Catppuccin Mocha"
            assert app.current_theme.name == "Catppuccin Mocha"

    asyncio.run(exercise())
