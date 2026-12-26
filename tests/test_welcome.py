import asyncio
import sqlite3
import tomllib

from shiori.tui.app import ShioriApp
from shiori.tui.terminal import TerminalDetector
from shiori.tui.welcome import (
    InfoScreen,
    WelcomeScreen,
    editor_line_numbers,
    editor_soft_wrap,
    save_theme,
    save_ui_setting,
    selected_theme,
)


def test_welcome_navigation_and_start_opens_existing_explorer(db):
    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            welcome = app.screen
            assert isinstance(welcome, WelcomeScreen)
            assert str(welcome.query_one("#welcome-logo").renderable) == "栞"
            await pilot.press("down", "enter")
            assert isinstance(app.screen, InfoScreen)
            assert app.screen.section == "Themes"
            await pilot.press("escape")
            await pilot.press("1")
            assert app.query_one("#explorer")

    asyncio.run(exercise())


def test_welcome_escape_opens_explorer_once_and_stops_intro(db, monkeypatch):
    from shiori.core.notes import create_note

    note = create_note("Visible after Escape", db=db)
    transitions = []
    original_transition = ShioriApp.activate_explorer_from_welcome

    async def observe_transition(app):
        transitions.append(app)
        await original_transition(app)

    monkeypatch.setattr(ShioriApp, "activate_explorer_from_welcome", observe_transition)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True)
        async with app.run_test(size=(80, 24)) as pilot:
            assert isinstance(app.screen, WelcomeScreen)
            welcome = app.screen
            await pilot.pause(0.05)
            await pilot.press("escape")
            await pilot.pause(0.2)
            assert app.screen is app.screen_stack[0]
            assert len(app.screen_stack) == 1
            assert [row[0].id for row in app.visible_rows] == [note.id]
            assert app.focused is app.query_one("#explorer")
            assert app._welcome_transition_pending is False
            assert app._show_intro is False
            assert welcome._logo_timer is None
            assert all(widget.id != "calligraphy-intro" for widget in app.query("*"))
            assert transitions == [app]

    asyncio.run(exercise())


def test_escape_after_welcome_keeps_explorer_editor_behavior(db):
    from shiori.core.notes import create_note

    note = create_note("Open me", "Existing content", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("enter")
            await pilot.pause(0.2)
            await pilot.press("enter")
            await pilot.pause()
            assert app.open_note_id == note.id
            assert app.query_one("#note-content").text == note.content
            await pilot.press("escape")
            assert app.open_note_id == note.id
            assert app._panel == "explorer"

    asyncio.run(exercise())


def test_rapid_welcome_escape_uses_one_transition(db, monkeypatch):
    from shiori.core.notes import create_note

    note = create_note("Rapid escape", db=db)
    transitions = []
    original_transition = ShioriApp.activate_explorer_from_welcome

    async def observe_transition(app):
        transitions.append(app)
        await original_transition(app)

    monkeypatch.setattr(ShioriApp, "activate_explorer_from_welcome", observe_transition)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("escape", "escape", "escape")
            await pilot.pause(0.2)
            assert len(app.screen_stack) == 1
            assert app.cursor_id == note.id
            assert app.row_widgets[note.id].is_mounted
            assert app.row_widgets[note.id].region.width > 0
            assert app.row_widgets[note.id].region.height > 0
            assert app.focused is app.query_one("#explorer")
            assert transitions == [app]

    asyncio.run(exercise())


def test_welcome_escape_and_start_enter_have_equivalent_results(db):
    from shiori.core.notes import create_note

    note = create_note("Same Start result", db=db)

    async def result_for(key):
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press(key)
            await pilot.pause(0.2)
            return (
                type(app.screen_stack[-1]).__name__,
                tuple(row[0].id for row in app.visible_rows),
                app.cursor_id,
                app.focused is app.query_one("#explorer"),
                app.row_widgets[note.id].region.width,
                app.row_widgets[note.id].region.height,
            )

    async def exercise():
        start_result = await result_for("enter")
        escape_result = await result_for("escape")
        assert start_result == escape_result
        assert escape_result[1] == (note.id,)
        assert escape_result[2] == note.id
        assert escape_result[3]
        assert escape_result[4] > 0 and escape_result[5] > 0

    asyncio.run(exercise())


def test_theme_switch_applies_and_persists_config(db, tmp_path, monkeypatch):
    from shiori.core.notes import create_note

    note = create_note("Theme check", db=db)
    path = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: path)
    save_theme("Shiori Classic")
    save_ui_setting("kanagawa_background_mode", "transparent")
    assert selected_theme() == "Shiori Classic"
    assert tomllib.loads(path.read_text())["ui"]["theme"] == "Shiori Classic"

    async def exercise():
        capabilities = TerminalDetector.detect({"TERM": "xterm-ghostty"})
        monkeypatch.setattr("shiori.tui.app.TerminalDetector.detect", lambda: capabilities)
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("down", "enter", "up", "enter")
            assert app.active_theme == "Kanagawa Wave"
            assert app.ansi_color is True
            assert app.current_theme.background == "ansi_default"
            assert app.screen.query_one("#info-content").styles.color.hex == "#DCD7BA"
            assert app.screen.styles.background.ansi == -1
            await pilot.press("escape")
            assert isinstance(app.screen, WelcomeScreen)
            assert app.screen.query_one("#welcome-name").styles.color.hex == "#7E9CD8"
            await pilot.press("1")
            await pilot.pause()
            assert app.query_one("#explorer")
            root_screen = app.screen
            for selector in (
                "#panes", "#explorer-pane", "#explorer", "#editor-pane",
                "#note-title", "#note-content", "#key-hints",
            ):
                assert root_screen.query_one(selector).styles.background.ansi == -1
            root_screen.query_one("#note-title").disabled = False
            assert root_screen.query_one("#note-title").styles.opacity == 1
            assert root_screen.query_one("#note-title").styles.color.hex == "#7E9CD8"
            assert app.query_one("#editor-heading").styles.color.hex == "#727169"
            assert app.row_widgets[next(iter(app.row_widgets))].styles.color.hex == "#DCD7BA"
            assert app.row_widgets[next(iter(app.row_widgets))].styles.background.hex == "#2D4F67"
            await pilot.press("j")
            assert app.row_widgets[note.id].styles.background.hex == "#2D4F67"
            app.apply_theme("Shiori Classic")
            await pilot.pause()
            assert app.query_one("#note-title").styles.color.hex == "#F0E8ED"
            assert app.row_widgets[next(iter(app.row_widgets))].styles.color.hex == "#F0E8ED"
            assert app.query_one("#editor-heading").styles.color.hex == "#858B98"
            assert app.ansi_color is False
            assert app.current_theme.background == "#111318"
            assert app.query_one("#panes").styles.background.hex == "#111318"
            assert app.query_one("#key-hints").styles.background.hex == "#191C22"
            assert app.query_one("#search").styles.background.hex == "#1A1D24"
            await pilot.press("n")
            await pilot.pause()
            assert app.query_one("#inline-input").styles.background.hex == "#20232B"
            await pilot.press("escape")
            assert app.query_one("#note-content").styles.background.a == 0
            app.apply_theme("Kanagawa Wave")
            await pilot.pause()
            assert app.query_one("#note-title").styles.color.hex == "#7E9CD8"
            assert app.ansi_color is True
            assert app.query_one("#panes").styles.background.ansi == -1
            assert app.query_one("#key-hints").styles.background.ansi == -1
            assert app.query_one("#note-content").styles.background.ansi == -1
            assert app.query_one("#explorer-heading").styles.color.hex == "#7E9CD8"

    asyncio.run(exercise())


def test_classic_default_and_explicit_preference_survive_restart(db, tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: path)
    assert selected_theme() == "Shiori Classic"

    async def launch_and_check(expected):
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)):
            assert app.active_theme == expected
            assert app.theme == expected

    asyncio.run(launch_and_check("Shiori Classic"))
    save_theme("Kanagawa Wave")
    assert selected_theme() == "Kanagawa Wave"
    asyncio.run(launch_and_check("Kanagawa Wave"))


def test_editor_help_and_welcome_resize(db, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: config)
    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(42, 12)) as pilot:
            assert "栞" in str(app.screen.query_one("#welcome-logo").renderable)
            await pilot.press("3", "escape")
            await pilot.press("3", "enter")
            editor = app.screen_stack[0].query_one("#note-content")
            assert editor.soft_wrap is False
            assert editor.show_line_numbers is False
            assert app.screen.section == "Editor"
            assert "Soft wrap: Off" in str(app.screen.query_one("#info-content").renderable)
            assert "Line numbers: Off" in str(app.screen.query_one("#info-content").renderable)
            await pilot.press("l")
            assert editor.show_line_numbers is True
            await pilot.press("enter")
            assert editor.soft_wrap is True
            await pilot.press("l")
            assert editor.show_line_numbers is False
            await pilot.press("escape")
            await pilot.press("4", "enter")
            help_text = str(app.screen.query_one("#info-content").renderable)
            assert "n              Create a new root note" in help_text
            assert "s              Create a subnote" in help_text
            await pilot.press("escape")
            await pilot.resize_terminal(100, 32)
            assert app.screen.query_one("#welcome-menu").region.width <= 100

    asyncio.run(exercise())


def test_font_soft_wrap_setting_persists(db, tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: path)
    save_ui_setting("editor_soft_wrap", False)
    assert editor_soft_wrap() is False
    save_ui_setting("editor_line_numbers", True)
    assert editor_line_numbers() is True
    save_theme("Kanagawa Wave")
    assert editor_soft_wrap() is False
    assert editor_line_numbers() is True
    assert selected_theme() == "Kanagawa Wave"


def test_saved_editor_typography_is_loaded_on_restart(db, tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: path)
    save_ui_setting("editor_soft_wrap", False)
    save_ui_setting("editor_line_numbers", True)

    async def exercise():
        app = ShioriApp(database_path=db.path, no_animation=True)
        async with app.run_test(size=(80, 24)):
            editor = app.query_one("#note-content")
            assert editor.soft_wrap is False
            assert editor.show_line_numbers is True

    asyncio.run(exercise())


def test_start_displays_existing_roots_and_preserves_nested_tree(db):
    from shiori.core.notes import create_note

    first = create_note("First root", db=db)
    create_note("Second root", db=db)
    child = create_note("Nested child", parent_id=first.id, db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(100, 30)) as pilot:
            assert [row[0].title for row in app.visible_rows] == ["First root", "Second root"]
            await pilot.press("1")
            assert app.screen_stack[0].query_one("#explorer")
            assert [row[0].title for row in app.visible_rows] == ["First root", "Second root"]
            await pilot.press("l")
            await pilot.pause()
            assert [row[0].title for row in app.visible_rows] == ["First root", "Nested child", "Second root"]
            await pilot.press("j", "enter")
            await pilot.pause()
            assert app.open_note_id == child.id

    asyncio.run(exercise())


def test_start_keeps_already_rendered_explorer_rows_mounted(db):
    from shiori.core.notes import create_note

    note = create_note("Already rendered", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(100, 30)) as pilot:
            widget = app.row_widgets[note.id]
            before_region = widget.region
            assert before_region.width > 0 and before_region.height > 0
            await pilot.press("1")
            await pilot.pause()
            assert app.screen_stack[-1] is app.screen_stack[0]
            assert app.row_widgets[note.id] is widget
            assert widget.region.width > 0 and widget.region.height > 0
            children = app.query_one("#explorer").children
            assert len(children) == 1 and children[0] is widget
            assert app.cursor_id == note.id and widget.has_class("cursor")
            assert app.focused is app.query_one("#explorer")

    asyncio.run(exercise())


def test_start_open_note_load_does_not_schedule_noop_autosave(db):
    from shiori.core.notes import create_note, get_note

    note = create_note("Editor load check", "Existing body", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.press("1", "enter")
            await pilot.pause(0.2)
            assert app.open_note_id == note.id
            assert str(app.query_one("#editor-heading").renderable) == note.title
            assert app.query_one("#note-title").value == ""
            assert app.query_one("#note-content").text == note.content
            assert not app.dirty
            assert get_note(note.id, db=db).updated_at == note.updated_at

    asyncio.run(exercise())


def test_start_with_empty_database_keeps_same_database_file(db):
    database_path = db.path

    async def exercise():
        app = ShioriApp(database_path=database_path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            assert app.visible_rows == []
            assert app.database.path == database_path
            from shiori.core.notes import create_note
            create_note("Added while welcome is open", db=app.database)
            await pilot.press("1")
            await pilot.pause()
            assert [row[0].title for row in app.visible_rows] == ["Added while welcome is open"]

    asyncio.run(exercise())


def test_default_database_discovery_loads_existing_legacy_notes_and_folders(tmp_path, monkeypatch):
    from shiori.core.notes import create_note
    from shiori.core.tree import create_folder
    from shiori.db.database import get_database

    legacy = tmp_path / "NOTCH"
    current = tmp_path / "SHIORI"
    legacy.mkdir()
    existing_path = legacy / "notch.db"
    existing = get_database(existing_path)
    create_note("Existing root", db=existing)
    folder = create_folder("Legacy folder", db=existing)
    create_note("Folder note", parent_id=folder.id, db=existing)
    monkeypatch.setattr("shiori.db.database._data_dirs", lambda: (legacy, current))

    async def exercise():
        app = ShioriApp(show_welcome=True, no_animation=True)
        async with app.run_test(size=(100, 30)) as pilot:
            assert app.database.path == existing_path
            assert [(row[0].title, row[1]) for row in app.visible_rows] == [
                ("Existing root", 0), ("Legacy folder", 0)
            ]
            await pilot.press("1")
            await pilot.pause()
            assert app.database.path == existing_path
            assert [(row[0].title, row[1]) for row in app.visible_rows] == [
                ("Existing root", 0), ("Legacy folder", 0)
            ]
            await pilot.press("j", "j", "l")
            assert [(row[0].title, row[1]) for row in app.visible_rows] == [
                ("Existing root", 0), ("Legacy folder", 0), ("Folder note", 1)
            ]

    asyncio.run(exercise())


def test_start_reports_database_query_errors_instead_of_hiding_them(db, monkeypatch):
    import shiori.tui.app as tui_app
    from shiori.core.notes import create_note

    create_note("Existing", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(80, 24)) as pilot:
            messages = []
            monkeypatch.setattr(app, "notify", lambda message, **kwargs: messages.append(str(message)))

            def fail_query(**kwargs):
                raise sqlite3.OperationalError("disk I/O error")

            monkeypatch.setattr(tui_app, "list_nodes", fail_query)
            await pilot.press("1")
            await pilot.pause()
            assert any("disk I/O error" in message for message in messages)
            assert app.visible_rows[0][0].title == "Existing"

    asyncio.run(exercise())


def test_deeply_nested_notes_render_at_each_depth(db):
    from shiori.core.notes import create_note

    root = create_note("Root", db=db)
    child = create_note("Child", parent_id=root.id, db=db)
    create_note("Grandchild", parent_id=child.id, db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True, no_animation=True)
        async with app.run_test(size=(90, 28)) as pilot:
            await pilot.press("1", "j", "l", "l", "l")
            assert [(row[0].title, row[1]) for row in app.visible_rows] == [
                ("Root", 0), ("Child", 1), ("Grandchild", 2)
            ]

    asyncio.run(exercise())


def test_logo_animation_settles_once_on_exact_glyph(db):
    async def exercise():
        app = ShioriApp(database_path=db.path, show_welcome=True)
        async with app.run_test(size=(80, 24)) as pilot:
            logo = app.screen.query_one("#welcome-logo")
            await pilot.pause(0.5)
            assert str(logo.renderable) == "栞"
            color = logo.styles.color
            await pilot.pause(0.3)
            assert logo.styles.color == color
            assert app.screen.query_one("#welcome-menu")

    asyncio.run(exercise())
