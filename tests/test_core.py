from pathlib import Path

import pytest

from shiori.core.export import export_all, export_note
from shiori.core.notes import create_note, delete_note, edit_note, get_note, list_notes, set_pinned
from shiori.core.organization import add_tag, list_collections, list_tags, remove_tag, set_collection
from shiori.core.search import search_notes
from shiori.db.database import Database


def test_create_edit_persist_and_unique_ids(db):
    first = create_note("First", "alpha body", db=db)
    second = create_note("Second", "beta body", db=db)
    assert first.id != second.id
    assert get_note(first.id, db=Database(db.path)).content == "alpha body"
    changed = edit_note(first.id, title="Updated", content="gamma body", db=db)
    assert changed.title == "Updated"
    assert changed.updated_at >= first.updated_at
    assert [n.title for n in search_notes("gamma", db=db)] == ["Updated"]
    assert [n.id for n in search_notes("Second", db=db)] == [second.id]
    assert not search_notes('" OR *', db=db)


def test_invalid_inputs_and_unknown_ids(db):
    with pytest.raises(ValueError, match="title"):
        create_note("  ", db=db)
    with pytest.raises(ValueError, match="No note"):
        get_note("missing", db=db)
    note = create_note("Okay", db=db)
    with pytest.raises(ValueError, match="title"):
        edit_note(note.id, title=" ", db=db)
    with pytest.raises(ValueError, match="query"):
        search_notes("  ", db=db)


def test_create_note_metadata_is_atomic(db):
    with pytest.raises(ValueError, match="Tag name"):
        create_note("Must not remain", tags=[""] , collection="Valid", db=db)
    assert list_notes(db=db) == []
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0] == 0


def test_delete_and_fts_trigger_sync(db):
    note = create_note("Before", "unique phoenix", db=db)
    assert search_notes("phoenix", db=db)
    edit_note(note.id, title="After", content="changed", db=db)
    assert search_notes("phoenix", db=db) == []
    assert search_notes("changed", db=db)
    delete_note(note.id, db=db)
    assert search_notes("changed", db=db) == []
    assert list_notes(db=db) == []


def test_recent_order_is_by_modification_even_with_pins(db):
    pinned = create_note("Pinned earlier", db=db)
    set_pinned(pinned.id, True, db=db)
    latest = create_note("Latest", db=db)
    assert list_notes(db=db, section="all")[0].id == pinned.id
    assert list_notes(db=db, section="recent")[0].id == latest.id


def test_tags_collections_and_pinning(db):
    note = create_note("Organized", db=db)
    add_tag(note.id, "Work", db=db)
    add_tag(note.id, "Ideas", db=db)
    set_collection(note.id, "Projects", db=db)
    set_pinned(note.id, True, db=db)
    current = get_note(note.id, db=db)
    assert current.tags == ("Ideas", "Work")
    assert current.collection == "Projects"
    assert [x.id for x in list_notes(db=db, section="pinned", tag="work", collection="projects")] == [note.id]
    assert "Work" in list_tags(db=db)
    assert "Projects" in list_collections(db=db)
    remove_tag(note.id, "work", db=db)
    assert get_note(note.id, db=db).tags == ("Ideas",)
    set_collection(note.id, None, db=db)
    set_pinned(note.id, False, db=db)
    assert not get_note(note.id, db=db).pinned_at
    assert get_note(note.id, db=db).collection is None


def test_unicode_names_are_casefold_unique(db):
    note = create_note("Unicode", db=db)
    add_tag(note.id, "Straße", db=db)
    add_tag(note.id, "STRASSE", db=db)
    assert len(list_tags(db=db)) == 1
    set_collection(note.id, "München", db=db)
    assert list_notes(db=db, collection="MÜNCHEN")[0].id == note.id
    add_tag(note.id, "café", db=db)
    assert list_notes(db=db, tag="cafe\u0301")[0].id == note.id


def test_exports_and_no_overwrite(db, tmp_path: Path):
    note = create_note("A / Note", "body", db=db)
    md = tmp_path / "note.md"
    assert export_note(note.id, md, db=db).read_text(encoding="utf-8").startswith("# A / Note")
    with pytest.raises(FileExistsError):
        export_note(note.id, md, db=db)
    invalid = tmp_path / "invalid.txt"
    with pytest.raises(ValueError, match="Format"):
        export_note(note.id, invalid, format="html", db=db)
    assert not invalid.exists()
    assert len(export_all(tmp_path / "all", format="text", db=db)) == 1


def test_bulk_export_collision_does_not_partially_write(db, tmp_path: Path):
    alpha = create_note("Alpha", db=db)
    create_note("Beta", db=db)
    target = tmp_path / "bulk"
    target.mkdir()
    (target / f"Alpha-{alpha.id}.md").write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        export_all(target, db=db)
    assert list(target.iterdir()) == [target / f"Alpha-{alpha.id}.md"]


def test_initialization_is_repeatable_and_migration_is_tracked(tmp_path: Path):
    db = Database(tmp_path / "nested" / "notch.db")
    db.initialize()
    note = create_note("Keep me", db=db)
    db.initialize()
    assert get_note(note.id, db=db).title == "Keep me"
    with db.connect() as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 3
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_refuses_database_from_newer_schema(tmp_path: Path):
    db = Database(tmp_path / "newer.db")
    db.initialize()
    with db.transaction() as conn:
        conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(99, 'future')")
    with pytest.raises(RuntimeError, match="newer SHIORI version"):
        db.initialize()


def test_memory_database_is_rejected_instead_of_silently_resetting():
    with pytest.raises(ValueError, match="file-backed"):
        Database(":memory:")
