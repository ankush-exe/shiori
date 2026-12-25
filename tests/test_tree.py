import sqlite3
from importlib.resources import files

import pytest

from shiori.core.notes import create_note, get_note, list_notes
from shiori.core.organization import add_tag, set_collection
from shiori.core.search import search_notes
from shiori.core.tree import create_folder, create_workspace, delete_node, list_nodes, list_workspaces, move_node, node_path, reorder_node, set_metadata
from shiori.db.database import Database


def test_nested_folders_and_notes_have_stable_paths(db):
    root = create_folder("Computer Science", db=db)
    programming = create_folder("Programming", parent_id=root.id, db=db)
    python = create_folder("Python", parent_id=programming.id, db=db)
    oop = create_note("OOP", "classes", parent_id=python.id, db=db)
    decorators = create_note("Decorators", "functions", parent_id=python.id, db=db)
    child = create_note("Examples", "code", parent_id=oop.id, db=db)

    assert get_note(child.id, db=db).path == "Workspace / Computer Science / Programming / Python / OOP / Examples"
    assert node_path(decorators.id, db=db) == "Workspace / Computer Science / Programming / Python / Decorators"
    assert {note.id for note in list_notes(db=db)} == {oop.id, decorators.id, child.id}
    assert {node.kind for node in list_nodes(db=db)} == {"folder", "note"}
    assert [(note.id, note.path) for note in search_notes("code", db=db)] == [(child.id, "Workspace / Computer Science / Programming / Python / OOP / Examples")]


def test_prevent_cycles_and_invalid_parents(db):
    parent = create_note("Parent", db=db)
    child = create_note("Child", parent_id=parent.id, db=db)
    folder = create_folder("Folder", db=db)

    with pytest.raises(ValueError, match="descendants"):
        move_node(parent.id, child.id, db=db)
    with pytest.raises(ValueError, match="Folders can only"):
        move_node(folder.id, parent.id, db=db)
    with pytest.raises(ValueError, match="parent node"):
        create_note("Orphan", parent_id="missing", db=db)


def test_move_and_reorder_nodes(db):
    first = create_note("First", db=db)
    second = create_note("Second", db=db)
    folder = create_folder("Folder", db=db)
    swapped = reorder_node(first.id, 1, db=db)
    assert swapped.sort_order == 1
    moved = move_node(second.id, folder.id, db=db)
    assert moved.parent_id == folder.id
    assert get_note(second.id, db=db).path == "Workspace / Folder / Second"


def test_deleting_parent_never_cascades_nested_notes_or_fts(db):
    parent = create_note("Parent", "parent searchable", db=db)
    child = create_note("Child", "child searchable", parent_id=parent.id, db=db)
    grandchild = create_note("Grandchild", "grandchild searchable", parent_id=child.id, db=db)
    with pytest.raises(ValueError, match="child items"):
        delete_node(parent.id, db=db)
    assert {note.id for note in list_notes(db=db)} == {parent.id, child.id, grandchild.id}
    delete_node(grandchild.id, db=db)
    delete_node(child.id, db=db)
    delete_node(parent.id, db=db)
    assert list_notes(db=db) == []
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tree_nodes").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM notes_fts").fetchone()[0] == 0
    with pytest.raises(ValueError, match="No node"):
        move_node(grandchild.id, None, db=db)


def test_deleting_folder_with_children_is_blocked(db):
    folder = create_folder("Languages", db=db)
    nested = create_folder("Python", parent_id=folder.id, db=db)
    note = create_note("Closures", "nested content", parent_id=nested.id, db=db)
    with pytest.raises(ValueError, match="child items"):
        delete_node(folder.id, db=db)
    assert {item.id for item in list_nodes(db=db)} == {folder.id, nested.id, note.id}
    delete_node(note.id, db=db)
    delete_node(nested.id, db=db)
    delete_node(folder.id, db=db)
    assert list_nodes(db=db) == []
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM notes_fts").fetchone()[0] == 0


def test_v1_database_migrates_without_changing_note_data(tmp_path):
    path = tmp_path / "v1.db"
    db = Database(path)
    with sqlite3.connect(path) as conn:
        conn.executescript(files("shiori.db.migrations").joinpath("001_initial.sql").read_text(encoding="utf-8"))
        conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("INSERT INTO schema_migrations VALUES(1,'now')")
        conn.execute("INSERT INTO collections VALUES('collection','Archive','archive','now','now')")
        conn.execute("INSERT INTO notes(id,title,content,created_at,updated_at,collection_id) VALUES('legacy-id','V1 note','preserved markdown','created','updated','collection')")
        conn.execute("INSERT INTO tags VALUES('tag','existing','existing','now')")
        conn.execute("INSERT INTO note_tags VALUES('legacy-id','tag')")
    db.initialize()
    restored = get_note("legacy-id", db=db)
    assert restored.id == "legacy-id"
    assert restored.title == "V1 note"
    assert restored.content == "preserved markdown"
    assert restored.tags == ("existing",)
    assert restored.collection == "Archive"
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3]


def test_v2_migration_preserves_folder_note_data_and_prevents_sql_cascade(tmp_path):
    path = tmp_path / "v2-copy.db"
    db = Database(path)
    with sqlite3.connect(path) as conn:
        conn.executescript(files("shiori.db.migrations").joinpath("001_initial.sql").read_text(encoding="utf-8"))
        conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("INSERT INTO schema_migrations VALUES(1,'now')")
        conn.execute("INSERT INTO notes(id,title,content,created_at,updated_at,pinned_at) VALUES('legacy-note','Legacy child','preserve me','created','updated','pinned')")
        conn.execute("INSERT INTO tags VALUES('legacy-tag','kept','kept','now')")
        conn.execute("INSERT INTO note_tags VALUES('legacy-note','legacy-tag')")
        conn.executescript(files("shiori.db.migrations").joinpath("002_hierarchy.sql").read_text(encoding="utf-8"))
        conn.execute("INSERT INTO schema_migrations VALUES(2,'now')")
        conn.execute("INSERT INTO tree_nodes(id,workspace_id,parent_id,kind,title,sort_order,metadata,created_at,updated_at) VALUES('legacy-folder','default',NULL,'folder','Archive',0,'{\"keep\":true}','created','updated')")
        conn.execute("UPDATE tree_nodes SET parent_id='legacy-folder' WHERE id='legacy-note'")
        conn.execute("UPDATE tree_nodes SET metadata='{\"status\":\"draft\"}' WHERE id='legacy-note'")

    db.initialize()
    restored = get_note("legacy-note", db=db)
    assert restored.id == "legacy-note"
    assert restored.content == "preserve me"
    assert (restored.created_at, restored.updated_at) == ("created", "updated")
    assert restored.pinned_at == "pinned"
    assert restored.tags == ("kept",)
    assert restored.metadata == {"status": "draft"}
    assert restored.path == "Workspace / Archive / Legacy child"
    assert [note.id for note in search_notes("preserve", db=db)] == ["legacy-note"]
    assert next(node for node in list_nodes(db=db) if node.id == "legacy-folder").metadata == {"keep": True}
    with db.connect() as conn:
        assert [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3]
        with pytest.raises(sqlite3.IntegrityError, match="child nodes"):
            conn.execute("DELETE FROM tree_nodes WHERE id='legacy-folder'")
        assert conn.execute("SELECT id FROM notes WHERE id='legacy-note'").fetchone()[0] == "legacy-note"


def test_tree_constraints_reject_cross_workspace_parent(db):
    with db.transaction() as conn:
        conn.execute("INSERT INTO workspaces VALUES('other','Other','now','now')")
    root = create_folder("Root", db=db)
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO tree_nodes(id,workspace_id,parent_id,kind,title,created_at,updated_at) VALUES('bad','other',?,'note','Bad','now','now')", (root.id,))


def test_metadata_workspaces_and_filter_search(db):
    workspace = create_workspace("Research", db=db)
    assert workspace in list_workspaces(db=db)
    root = create_folder("Languages", workspace_id=workspace.id, db=db)
    note = create_note("Python", "decorators and closures", parent_id=root.id, workspace_id=workspace.id, metadata={"status": "draft"}, db=db)
    add_tag(note.id, "study", db=db)
    set_collection(note.id, "courses", db=db)
    assert note.metadata == {"status": "draft"}
    changed = set_metadata(note.id, {"status": "ready", "level": 2}, db=db)
    assert changed.metadata == {"status": "ready", "level": 2}
    assert [match.id for match in search_notes("decorators tag:STUDY collection:courses", db=db)] == [note.id]
    assert [match.path for match in search_notes("tag:study", db=db)] == ["Research / Languages / Python"]


def test_failed_migration_rolls_back_schema_and_keeps_v1_data(tmp_path):
    path = tmp_path / "broken-v1.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(files("shiori.db.migrations").joinpath("001_initial.sql").read_text(encoding="utf-8"))
        conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("INSERT INTO schema_migrations VALUES(1,'now')")
        conn.execute("INSERT INTO notes(id,title,content,created_at,updated_at) VALUES('empty-title','','body','created','updated')")
    db = Database(path)
    with pytest.raises(sqlite3.IntegrityError):
        db.initialize()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT id,content FROM notes").fetchall() == [("empty-title", "body")]
        assert conn.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='tree_nodes'").fetchall() == []
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE notes SET title='Recovered' WHERE id='empty-title'")
    db.initialize()
    assert get_note("empty-title", db=db).content == "body"
