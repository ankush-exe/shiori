import asyncio
import os
import sqlite3
import threading
from xml.etree import ElementTree

import pytest

from shiori.core.notes import create_note, get_note, list_notes
from shiori.core.tree import create_folder, list_nodes
from shiori.tui.app import NoteEditor, ShioriApp
from shiori.tui.terminal import TerminalDetector
from shiori.tui.welcome import THEMES, save_ui_setting
from textual.app import App
from textual.widgets import Input, Static, TextArea
import shiori.tui.app as tui_app


def assert_tree_depths(app, expected):
    assert [(row[0].id, row[1]) for row in app.visible_rows] == expected
    for node_id, depth in expected:
        assert app.row_widgets[node_id].styles.padding.left == depth * 2


def rendered_title_x(app, title):
    svg = ElementTree.fromstring(app.export_screenshot())
    positions = []
    for element in svg.iter():
        if element.tag.rsplit("}", 1)[-1] != "text":
            continue
        text = "".join(element.itertext()).replace("\u00a0", " ")
        if title not in text:
            continue
        prefix = 2 if text.startswith(("▾ ", "▸ ")) else len(text) - len(text.lstrip(" "))
        text_length = float(element.attrib.get("textLength", len(text) * 12.2))
        cell_width = text_length / max(1, len(text))
        positions.append(float(element.attrib["x"]) + prefix * cell_width)
    assert positions, f"No rendered text found for {title!r}"
    return min(positions)


def test_tui_has_two_panels_and_inline_note_creation_saves_editor(db):
    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("n")
            assert "Enter confirm" in str(app.query_one("#key-hints").render())
            inline = app.query_one("#inline-input", Input)
            inline.value = "From TUI"
            await pilot.press("enter")
            await pilot.pause()

            assert app.query_one("#explorer-pane")
            assert app.query_one("#editor-pane")
            assert app.focused.id == "note-content"
            assert "Ctrl+S save" in str(app.query_one("#key-hints").render())
            assert not app.query_one("#search", Input).display
            assert app.open_note_id is not None

            await pilot.press("c", "a", "p", "t", "u", "r", "e", "d")
            await pilot.press("ctrl+s")
            await pilot.pause()

        return app.open_note_id

    note_id = asyncio.run(exercise())
    saved = get_note(note_id, db=db)
    assert saved.title == "From TUI"
    assert saved.content == "captured"


def test_tui_escape_cancels_inline_note_creation(db):
    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("n")
            app.query_one("#inline-input", Input).value = "Cancelled"
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(exercise())
    assert list_notes(db=db) == []


def test_subnote_shortcut_creates_nested_notes_and_escape_returns_upward(db, monkeypatch):
    parent = create_note("Development", db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 10)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=parent.id)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("tab", "s")
            app.query_one("#inline-input", Input).value = "Python"
            await pilot.press("enter")
            await pilot.pause()
            child_id = app.open_note_id
            assert child_id is not None and get_note(child_id, db=db).parent_id == parent.id
            assert str(app.query_one("#editor-heading", Static).renderable) == "Development / Python"

            await pilot.press("tab", "s")
            app.query_one("#inline-input", Input).value = "SQLite"
            await pilot.press("enter")
            await pilot.pause()
            grandchild_id = app.open_note_id
            assert grandchild_id is not None and get_note(grandchild_id, db=db).parent_id == child_id
            app.query_one("#note-content", TextArea).text = "nested autosave"
            await pilot.press("ctrl+s")
            async with asyncio.timeout(2):
                while get_note(grandchild_id, db=db).content != "nested autosave":
                    await pilot.pause(0.02)

            await pilot.press("escape")
            await pilot.pause()
            assert app.open_note_id == child_id
            assert app.cursor_id == child_id
            await pilot.press("escape")
            await pilot.pause()
            assert app.open_note_id == parent.id
            await pilot.press("escape")
            assert app._panel == "explorer"
            assert app.cursor_id == parent.id

        return child_id, grandchild_id

    child_id, grandchild_id = asyncio.run(exercise())
    assert get_note(grandchild_id, db=db).path == "Workspace / Development / Python / SQLite"
    assert get_note(child_id, db=db).path == "Workspace / Development / Python"


def test_subnote_requires_a_selected_note_and_folder_creation_binding_is_absent(db):
    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("s")
            await pilot.pause()
            assert list_notes(db=db) == []

    asyncio.run(exercise())
    assert all("f" not in binding.key.split(",") for binding in ShioriApp.BINDINGS)
    assert "background: $shiori-base-bg" in ShioriApp.CSS
    assert THEMES["Kanagawa Wave"]["fg"] == "#DCD7BA"
    assert THEMES["Kanagawa Wave"]["accent"] == "#7E9CD8"
    assert "background: #1F1F28" in ShioriApp.CSS


def test_terminal_default_background_reaches_root_screen_and_editor(db, tmp_path, monkeypatch):
    note = create_note("Selected note", db=db)
    no_color_before = os.environ.get("NO_COLOR")
    config = tmp_path / "config.toml"
    monkeypatch.setattr("shiori.tui.welcome.config_path", lambda: config)
    capabilities = TerminalDetector.detect({"TERM": "xterm-ghostty"})
    monkeypatch.setattr("shiori.tui.app.TerminalDetector.detect", lambda: capabilities)
    save_ui_setting("kanagawa_background_mode", "transparent")

    async def exercise():
        app = ShioriApp(
            database_path=db.path,
            initial_note_id=note.id,
            no_animation=True,
        )
        async with app.run_test(size=(100, 32)) as pilot:
            app.apply_theme("Kanagawa Wave")
            await pilot.pause()
            # SGR 49 delegates the background to the terminal; ANSI color mode
            # prevents Textual from replacing it with its Monokai default.
            assert app.ansi_color
            assert not app.no_color
            assert app.styles.background.ansi == -1
            assert app.screen.styles.background.ansi == -1
            assert app.query_one("#note-content", TextArea).styles.background.ansi == -1
            for widget_id in (
                "#explorer-pane",
                "#explorer",
                "#editor-pane",
                "#key-hints",
            ):
                assert app.query_one(widget_id).styles.background.ansi == -1
            selected = app.row_widgets[note.id]
            assert selected.styles.background.rgb == (45, 79, 103)

    asyncio.run(exercise())
    assert os.environ.get("NO_COLOR") == no_color_before


def test_nested_note_autosaves_edits(db, monkeypatch):
    parent = create_note("Parent", db=db)
    child = create_note("Child", parent_id=parent.id, db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 0.15)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=child.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            app.query_one("#note-content", TextArea).text = "autosaved nested content"
            await pilot.pause(0.35)
            assert not app.dirty

    asyncio.run(exercise())
    assert get_note(child.id, db=db).content == "autosaved nested content"


def test_tui_inline_folder_and_note_rename(db):
    folder = create_folder("Languages", db=db)
    note = create_note("Python", parent_id=folder.id, db=db)
    note_id = note.id

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note_id)
        async with app.run_test(size=(100, 32)) as pilot:
            note = app.current_note
            assert note is not None
            assert note.path == "Workspace / Languages / Python"

            await pilot.press("tab")
            await pilot.press("h")
            assert app.cursor_id == folder.id
            await pilot.press("r")
            await pilot.pause()
            inline = app.query_one("#inline-input", Input)
            inline.value = "Programming"
            await pilot.press("enter")
            await pilot.pause()

        return note_id

    note_id = asyncio.run(exercise())
    assert get_note(note_id, db=db).path == "Workspace / Programming / Python"


def test_new_note_from_nested_note_does_not_nest_under_another_note(db, monkeypatch):
    parent = create_note("Parent note", db=db)
    child = create_note("Nested note", "before save", parent_id=parent.id, db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 10)

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("j", "l")
            await pilot.pause()
            await pilot.press("j", "enter")
            await pilot.pause()
            assert app.open_note_id == child.id

            app.query_one("#note-content", TextArea).text = "saved before making another note"
            await pilot.press("ctrl+s")
            async with asyncio.timeout(2):
                while get_note(child.id, db=db).content != "saved before making another note":
                    await pilot.pause(0.02)
            assert app._panel == "editor"
            await pilot.press("tab")
            await pilot.press("n")
            await pilot.pause()
            assert app.inline_parent_id is None
            app.query_one("#inline-input", Input).value = "Independent note"
            await pilot.press("enter")
            await pilot.pause()
            return app.current_note.id

    new_note_id = asyncio.run(exercise())
    new_note = get_note(new_note_id, db=db)
    assert new_note.title == "Independent note"
    assert new_note.parent_id is None
    assert new_note.path == "Workspace / Independent note"
    assert get_note(child.id, db=db).content == "saved before making another note"


def test_n_on_selected_root_note_creates_root_sibling_after_save(db):
    root_note = create_note("xyz", "before", db=db)
    root_folder = create_folder("Root folder", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=root_note.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.pause()
            root_note_x = rendered_title_x(app, "xyz")
            assert rendered_title_x(app, "Root folder/") == pytest.approx(root_note_x)
            app.query_one("#note-content", TextArea).text = "saved content"
            await pilot.press("ctrl+s")
            await pilot.pause()
            assert app.cursor_id == root_note.id
            await pilot.press("tab", "j")
            await pilot.pause()
            assert rendered_title_x(app, "xyz") == pytest.approx(rendered_title_x(app, "Root folder/"))
            await pilot.press("k", "n")
            await pilot.pause()
            assert app.inline_parent_id is None
            app.query_one("#inline-input", Input).value = "Root sibling"
            await pilot.pause()
            assert rendered_title_x(app, "Root sibling") == pytest.approx(root_note_x)
            await pilot.press("enter")
            await pilot.pause()
            new_note = app.current_note
            assert new_note is not None
            assert_tree_depths(app, [(root_note.id, 0), (root_folder.id, 0), (new_note.id, 0)])
            assert rendered_title_x(app, "Root sibling") == pytest.approx(root_note_x)
            return new_note.id

    new_note_id = asyncio.run(exercise())
    assert get_note(new_note_id, db=db).parent_id is None
    assert get_note(root_note.id, db=db).content == "saved content"


def test_n_on_selected_nested_note_always_creates_root_note(db):
    folder = create_folder("Folder", db=db)
    nested_note = create_note("xyz", parent_id=folder.id, db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("j", "l", "j")
            assert app.cursor_id == nested_note.id
            await pilot.press("n")
            await pilot.pause()
            assert app.inline_parent_id is None
            app.query_one("#inline-input", Input).value = "Root note"
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            new_note = app.current_note
            assert new_note is not None
            assert_tree_depths(app, [(folder.id, 0), (nested_note.id, 1), (new_note.id, 0)])
            return new_note.id

    new_note_id = asyncio.run(exercise())
    assert get_note(new_note_id, db=db).parent_id is None
    assert get_note(new_note_id, db=db).parent_id != nested_note.id


def test_n_on_selected_folder_still_creates_root_note(db):
    folder = create_folder("Folder", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("j")
            assert app.cursor_id == folder.id
            await pilot.press("n")
            await pilot.pause()
            assert app.inline_parent_id is None
            app.query_one("#inline-input", Input).value = "Root note"
            await pilot.press("enter")
            await pilot.pause()
            new_note = app.current_note
            assert new_note is not None
            assert_tree_depths(app, [(folder.id, 0), (new_note.id, 0)])
            return new_note.id

    new_note_id = asyncio.run(exercise())
    assert get_note(new_note_id, db=db).parent_id is None


def test_n_at_workspace_root_creates_root_note(db):
    root_note = create_note("Existing root note", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            assert app.cursor_id is None
            await pilot.press("n")
            await pilot.pause()
            assert app.inline_parent_id is None
            app.query_one("#inline-input", Input).value = "Another root note"
            await pilot.pause()
            assert rendered_title_x(app, "Another root note") == pytest.approx(rendered_title_x(app, "Existing root note"))
            await pilot.press("enter")
            await pilot.pause()
            new_note = app.current_note
            assert new_note is not None
            assert_tree_depths(app, [(root_note.id, 0), (new_note.id, 0)])
            return new_note.id

    new_note_id = asyncio.run(exercise())
    assert get_note(new_note_id, db=db).parent_id is None


def test_inline_rename_keeps_the_selected_node_depth(db):
    folder = create_folder("Parent folder", db=db)
    renamed = create_note("Rename me", parent_id=folder.id, db=db)
    sibling = create_note("Sibling", parent_id=folder.id, db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("j", "l", "j", "r")
            await pilot.pause()
            assert app.inline_node_id == renamed.id
            app.query_one("#inline-input", Input).value = "Renamed note"
            await pilot.pause()
            assert rendered_title_x(app, "Renamed") == pytest.approx(rendered_title_x(app, "Sibling"))
            await pilot.press("enter")
            await pilot.pause()
            assert_tree_depths(app, [(folder.id, 0), (renamed.id, 1), (sibling.id, 1)])
            assert rendered_title_x(app, "Renamed note") == pytest.approx(rendered_title_x(app, "Sibling"))

    asyncio.run(exercise())
    assert get_note(renamed.id, db=db).parent_id == folder.id


def test_tui_vim_navigation_search_and_tab_switching(db):
    folder = create_folder("A folder", db=db)
    child = create_note("Child note", parent_id=folder.id, db=db)
    last = create_note("Z root note", db=db, content="find this phrase")
    other = create_note("Other note", db=db, content="unrelated")

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("j")
            assert app.cursor_id == folder.id
            await pilot.press("l")
            await pilot.pause()
            assert [row[0].id for row in app.visible_rows] == [folder.id, child.id, last.id, other.id]

            await pilot.press("G")
            assert app.cursor_id == app.visible_rows[-1][0].id
            await pilot.press("g", "g")
            assert app.cursor_id == folder.id
            await pilot.press("j")
            assert app.cursor_id == child.id
            await pilot.press("enter")
            await pilot.pause()
            assert app.open_note_id == child.id
            assert app._panel == "editor"
            await pilot.press("tab")
            assert app._panel == "explorer"

            await pilot.press("slash")
            search = app.query_one("#search", Input)
            assert search.display
            search.value = "find this phrase"
            await pilot.press("enter")
            await pilot.pause()
            assert app.search_active
            assert [row[0].id for row in app.visible_rows] == [last.id]
            await pilot.press("enter")
            await pilot.pause()
            assert app.open_note_id == last.id

    asyncio.run(exercise())


def test_tui_delete_requires_confirmation_and_preserves_children(db):
    folder = create_folder("Delete this", db=db)
    note = create_note("Nested note", parent_id=folder.id, db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path)
        async with app.run_test(size=(100, 32)) as pilot:
            await pilot.press("j")
            await pilot.press("d")
            assert app.pending_delete_id == folder.id
            assert list_notes(db=db) == [get_note(note.id, db=db)]
            await pilot.press("escape")
            assert app.pending_delete_id is None
            await pilot.press("d")
            await pilot.press("y")
            await pilot.pause()
            assert app.pending_delete_id is None

    asyncio.run(exercise())
    assert {node.id for node in list_nodes(db=db)} == {folder.id, note.id}
    assert [item.id for item in list_notes(db=db)] == [note.id]


def test_editor_shortcuts_are_typed_literally_and_save(db):
    note = create_note("Editable", "", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            title = app.query_one("#note-title", Input)
            title.value = ""
            await pilot.press("q", "n", "j", "k", "slash", "r", "d")
            assert title.value == "qnjk/rd"

            await pilot.press("tab")
            await pilot.press("tab")
            assert app.focused is app.query_one("#note-content", TextArea)
            await pilot.press("n", "j", "k", "q", "slash", "r", "d")
            await pilot.press("ctrl+s")
            await pilot.pause()

    asyncio.run(exercise())
    saved = get_note(note.id, db=db)
    assert saved.title == "qnjk/rd"
    assert saved.content == "njkq/rd"
    assert len(list_notes(db=db)) == 1


def test_tui_forces_terminal_mouse_support_off(db, monkeypatch):
    requested = {}

    def capture_run(self, **kwargs):
        requested.update(kwargs)

    monkeypatch.setattr(App, "run", capture_run)
    ShioriApp(database_path=db.path).run(mouse=True)
    assert requested["mouse"] is False


def test_autosave_debounces_rapid_typing_and_saves_final_content(db, monkeypatch):
    note = create_note("Autosave", "", db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 0.12)
    original = tui_app.edit_note
    writes = []

    def record_write(*args, **kwargs):
        writes.append(kwargs.get("content"))
        return original(*args, **kwargs)

    monkeypatch.setattr(tui_app, "edit_note", record_write)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            app.query_one("#note-content", TextArea).text = "rapid typing"
            await pilot.pause(0.02)
            assert writes == []
            app.query_one("#note-content", TextArea).text = "rapid typing final"
            await pilot.pause(0.02)
            assert writes == []
            async with asyncio.timeout(2):
                while (
                    get_note(note.id, db=db).content != "rapid typing final"
                    or app.dirty
                ):
                    await pilot.pause(0.02)
            assert get_note(note.id, db=db).content == "rapid typing final"
            assert writes == ["rapid typing final"]
            await pilot.pause(0.2)
            assert writes == ["rapid typing final"]

    asyncio.run(exercise())


def test_switching_notes_flushes_pending_autosave(db, monkeypatch):
    first = create_note("First", "before", db=db)
    second = create_note("Second", "other", db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 10)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=first.id, start_editing=True)
        async with app.run_test(size=(100, 32)):
            editor = app.query_one("#note-content", TextArea)
            editor.text = "pending markdown\n**still here**"
            await app.open_note(second.id)
            assert app.open_note_id == second.id

    asyncio.run(exercise())
    assert get_note(first.id, db=db).content == "pending markdown\n**still here**"


def test_stale_autosave_snapshot_cannot_overwrite_newer_editor_content(db, monkeypatch):
    note = create_note("Race", "before", db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 10)
    original = tui_app.edit_note
    started = threading.Event()
    release = threading.Event()
    writes = []

    def controlled_write(*args, **kwargs):
        writes.append(kwargs["content"])
        if len(writes) == 1:
            started.set()
            assert release.wait(2)
        return original(*args, **kwargs)

    monkeypatch.setattr(tui_app, "edit_note", controlled_write)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            editor = app.query_one("#note-content", TextArea)
            editor.text = "first snapshot"
            await pilot.pause()
            save = asyncio.create_task(app._flush_pending_changes())
            assert await asyncio.to_thread(started.wait, 1)
            editor.text = "newer final content"
            await pilot.pause()
            release.set()
            assert await save

    asyncio.run(exercise())
    assert writes == ["first snapshot", "newer final content"]
    assert get_note(note.id, db=db).content == "newer final content"


def test_autosave_failure_keeps_editor_dirty_and_can_be_retried(db, monkeypatch):
    note = create_note("Failure", "before", db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 10)
    original = tui_app.edit_note

    def fail_write(*args, **kwargs):
        raise sqlite3.OperationalError("database is busy")

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(100, 32)):
            app.query_one("#note-content", TextArea).text = "unsaved draft"
            monkeypatch.setattr(tui_app, "edit_note", fail_write)
            assert not await app._flush_pending_changes()
            assert app.dirty
            assert app._save_error == "database is busy"
            assert app.query_one("#note-content", TextArea).text == "unsaved draft"
            monkeypatch.setattr(tui_app, "edit_note", original)
            assert await app._flush_pending_changes()

    asyncio.run(exercise())
    assert get_note(note.id, db=db).content == "unsaved draft"


def test_unmount_flushes_pending_editor_snapshot(db, monkeypatch):
    note = create_note("Shutdown", "before", db=db)
    monkeypatch.setattr(ShioriApp, "AUTOSAVE_DELAY", 10)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            app.query_one("#note-content", TextArea).text = "saved on shutdown"
            await pilot.pause()

    asyncio.run(exercise())
    assert get_note(note.id, db=db).content == "saved on shutdown"


def test_select_all_binding_is_scoped_to_note_editor(db):
    note = create_note("Selection", "first line\nsecond line", db=db)

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(100, 32)) as pilot:
            editor = app.query_one("#note-content", TextArea)
            assert isinstance(editor, NoteEditor)
            editor.focus()
            await pilot.press("super+a")
            await pilot.pause()
            assert editor.selected_text == "first line\nsecond line"
            await pilot.press("ctrl+a")
            await pilot.pause()
            assert editor.selected_text == "first line\nsecond line"
            assert app.query_one("#note-title", Input).value == ""
            assert str(app.query_one("#editor-heading", Static).renderable) == "Selection"
            previous_selection = editor.selection
            app.query_one("#note-title", Input).focus()
            await pilot.press("super+a")
            assert editor.selection == previous_selection

    asyncio.run(exercise())


def test_scrollbars_are_narrow_transient_and_still_scroll(db, monkeypatch):
    note = create_note("Long", "\n".join(f"line {n}" for n in range(100)), db=db)

    class HideTimer:
        def __init__(self, delay, callback):
            self.delay = delay
            self.callback = callback
            self.stopped = False

        def stop(self):
            self.stopped = True

    async def exercise():
        app = ShioriApp(database_path=db.path, initial_note_id=note.id, start_editing=True)
        async with app.run_test(size=(80, 16)) as pilot:
            editor = app.query_one("#note-content", NoteEditor)
            timers = []
            set_timer = editor.set_timer

            def capture_hide_timer(delay, callback=None, **kwargs):
                if callback != editor._hide_scrollbar:
                    return set_timer(delay, callback, **kwargs)
                timer = HideTimer(delay, callback)
                timers.append(timer)
                return timer

            monkeypatch.setattr(editor, "set_timer", capture_hide_timer)
            assert editor.styles.scrollbar_size_vertical == 1
            assert "scrollbar-visible" not in editor.classes
            editor.scroll_to(y=50, animate=False, force=True)
            await pilot.pause()
            assert editor.scroll_y > 0
            assert "scrollbar-visible" in editor.classes
            assert len(timers) == 1
            assert timers[-1].delay == editor.SCROLLBAR_HIDE_DELAY == 1.0
            editor.scroll_to(y=40, animate=False, force=True)
            assert len(timers) == 2
            assert timers[0].stopped
            assert not timers[1].stopped
            assert "scrollbar-visible" in editor.classes
            timers[-1].callback()
            assert "scrollbar-visible" not in editor.classes
            editor.scroll_to(y=25, animate=False, force=True)
            assert "scrollbar-visible" in editor.classes
            assert len(timers) == 3
            editor.scroll_to(y=0, animate=False, force=True)
            assert editor.scroll_y == 0
            assert timers[2].stopped

    asyncio.run(exercise())


def test_note_editor_shortcuts_remain_local_and_mouse_reporting_stays_disabled(db):
    bindings = {key for binding in NoteEditor.BINDINGS for key in binding.key.split(",")}
    assert {"ctrl+a", "super+a", "meta+a"} <= bindings
    assert not any("mouse" in binding.key for binding in NoteEditor.BINDINGS)

    requested = {}

    def capture_run(self, **kwargs):
        requested.update(kwargs)

    from textual.app import App as TextualApp

    original_run = TextualApp.run
    TextualApp.run = capture_run
    try:
        ShioriApp(database_path=db.path).run(mouse=True)
    finally:
        TextualApp.run = original_run
    assert requested["mouse"] is False
