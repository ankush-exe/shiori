"""Typer commands backed by SHIORI core services."""

from __future__ import annotations

from pathlib import Path
import sys
import sqlite3

import typer

from shiori import __version__
from shiori.core.export import export_all, export_note
from shiori.core.notes import create_note, delete_note, edit_note, get_note, list_notes, set_pinned
from shiori.core.organization import add_tag, list_collections, list_tags, remove_tag, set_collection
from shiori.core.search import search_notes
from shiori.core.tree import create_folder, descendants
from shiori.db.database import get_database
from shiori.updater import UpdateError, run_update

app = typer.Typer(help="Your thoughts. Never lost.", no_args_is_help=False, add_completion=True)


def _open_tui(*, database_path: Path | None, ctx: typer.Context, initial_note_id: str | None = None, start_editing: bool = False) -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        _fail(ValueError("The interactive workspace requires a terminal."))
    from shiori.tui.app import ShioriApp
    ShioriApp(
        database_path=database_path,
        initial_note_id=initial_note_id,
        start_editing=start_editing,
        no_animation=bool((ctx.obj or {}).get("no_animation")),
    ).run()


def _db_path(path: Path | None, ctx: typer.Context):
    selected_path = path or (ctx.obj or {}).get("db")
    return get_database(selected_path)


def _render(note) -> str:
    pin = " [pinned]" if note.pinned_at else ""
    return f"{note.id}  {note.path or note.title}{pin}"


def _fail(exc: Exception) -> None:
    typer.echo(f"Error: {exc}", err=True)
    raise typer.Exit(code=1)


@app.callback(invoke_without_command=True)
def main_callback(ctx: typer.Context, db: Path | None = typer.Option(None, "--db", help="Database file path (useful for scripts and tests)."), version: bool = typer.Option(False, "--version", help="Show the SHIORI version."), no_animation: bool = typer.Option(False, "--no-animation", help="Skip the calligraphy intro.")) -> None:
    ctx.ensure_object(dict)
    ctx.obj["db"] = db
    ctx.obj["no_animation"] = no_animation
    if version:
        typer.echo(f"shiori {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        try:
            _open_tui(database_path=db, ctx=ctx)
        except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
            _fail(exc)


@app.command()
def add(ctx: typer.Context, text: str | None = typer.Argument(None, help="Quick-capture text."), title: str | None = typer.Option(None, "--title", "-t"), content: str | None = typer.Option(None, "--content", "-c"), tag: list[str] = typer.Option([], "--tag"), collection: str | None = typer.Option(None, "--collection"), parent: str | None = typer.Option(None, "--parent", help="Parent note or folder ID."), db: Path | None = typer.Option(None, "--db")) -> None:
    """Create a note without opening the full-screen interface."""
    resolved_title = title or text
    resolved_content = content or ""
    if resolved_title is None:
        if not sys.stdin.isatty():
            _fail(ValueError("Provide text or --title when running noninteractively."))
        resolved_title = typer.prompt("Title")
        resolved_content = content if content is not None else typer.prompt("Content", default="")
    try:
        database = _db_path(db, ctx)
        note = create_note(resolved_title, resolved_content, db=database, tags=tag, collection=collection, parent_id=parent)
        typer.echo(f"Created {_render(get_note(note.id, db=database))}")
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def update(check: bool = typer.Option(False, "--check", help="Check for updates without downloading or installing."),
           yes: bool = typer.Option(False, "--yes", "-y", help="Confirm an available update automatically.")) -> None:
    """Update an official installer-managed SHIORI installation."""
    try:
        def confirm(prompt: str) -> bool:
            if not sys.stdin.isatty():
                raise UpdateError("interactive confirmation requires a terminal; rerun with --yes to approve the update")
            return typer.confirm(prompt, default=False)

        message = run_update(check=check, yes=yes, confirm=confirm)
        typer.echo(message)
    except (UpdateError, OSError) as exc:
        _fail(exc)


@app.command("list")
def list_command(ctx: typer.Context, pinned: bool = typer.Option(False, "--pinned"), recent: bool = typer.Option(False, "--recent"), tag: str | None = typer.Option(None, "--tag"), collection: str | None = typer.Option(None, "--collection"), limit: int | None = typer.Option(None, min=1), db: Path | None = typer.Option(None, "--db")) -> None:
    """List notes, with optional organization filters."""
    try:
        notes = list_notes(db=_db_path(db, ctx), section="pinned" if pinned else "recent" if recent else "all", tag=tag, collection=collection, limit=limit)
        if not notes:
            typer.echo("No notes found.")
        for note in notes:
            typer.echo(_render(note))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def folder(ctx: typer.Context, title: str, parent: str | None = typer.Option(None, "--parent", help="Parent folder ID."), db: Path | None = typer.Option(None, "--db")) -> None:
    """Create a folder in the workspace."""
    try:
        node = create_folder(title, parent_id=parent, db=_db_path(db, ctx))
        typer.echo(f"Created folder {node.id}  {node.title}")
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def search(ctx: typer.Context, query: str = typer.Argument(...), limit: int = typer.Option(50, min=1, max=1000), db: Path | None = typer.Option(None, "--db")) -> None:
    """Search note titles and content."""
    try:
        notes = search_notes(query, db=_db_path(db, ctx), limit=limit)
        if not notes:
            typer.echo("No matching notes.")
        for note in notes:
            snippet = note.content.replace("\n", " ")[:100]
            typer.echo(_render(note) + (f"\n  {snippet}" if snippet else ""))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def open(ctx: typer.Context, note_id: str, db: Path | None = typer.Option(None, "--db")) -> None:
    """Display a note."""
    try:
        note = get_note(note_id, db=_db_path(db, ctx))
        typer.echo(f"{note.title}\n{'=' * len(note.title)}\n\n{note.content}")
        typer.echo(f"\nPath: {note.path or note.title}")
        typer.echo(f"\nID: {note.id}  Created: {note.created_at}  Updated: {note.updated_at}")
        if note.tags:
            typer.echo("Tags: " + ", ".join(note.tags))
        if note.collection:
            typer.echo("Collection: " + note.collection)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def edit(ctx: typer.Context, note_id: str, title: str | None = typer.Option(None, "--title", "-t"), content: str | None = typer.Option(None, "--content", "-c"), db: Path | None = typer.Option(None, "--db")) -> None:
    """Edit a note; without field options, open it in the TUI editor."""
    try:
        if title is None and content is None:
            _open_tui(database_path=db, ctx=ctx, initial_note_id=note_id, start_editing=True)
            return
        database = _db_path(db, ctx)
        note = edit_note(note_id, title=title, content=content, db=database)
        typer.echo(f"Updated {_render(note)}")
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def delete(ctx: typer.Context, note_id: str, yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation."), db: Path | None = typer.Option(None, "--db")) -> None:
    """Delete a note after confirmation."""
    try:
        database = _db_path(db, ctx)
        note = get_note(note_id, db=database)
        if not yes:
            if not sys.stdin.isatty():
                _fail(ValueError("Use --yes to delete a note noninteractively."))
            child_count = len(descendants(note.id, db=database)) - 1
            warning = f" and {child_count} nested node(s)" if child_count else ""
            if not typer.confirm(f"Delete '{note.title}'{warning}?", abort=True):
                return
        delete_note(note.id, db=database)
        typer.echo("Note deleted.")
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def pin(ctx: typer.Context, note_id: str, db: Path | None = typer.Option(None, "--db")) -> None:
    """Pin a note."""
    try:
        typer.echo("Pinned " + _render(set_pinned(note_id, True, db=_db_path(db, ctx))))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def unpin(ctx: typer.Context, note_id: str, db: Path | None = typer.Option(None, "--db")) -> None:
    """Unpin a note."""
    try:
        typer.echo("Unpinned " + _render(set_pinned(note_id, False, db=_db_path(db, ctx))))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def tag(ctx: typer.Context, note_id: str, name: str, remove: bool = typer.Option(False, "--remove"), db: Path | None = typer.Option(None, "--db")) -> None:
    """Add or remove a tag on a note."""
    try:
        note = remove_tag(note_id, name, db=_db_path(db, ctx)) if remove else add_tag(note_id, name, db=_db_path(db, ctx))
        typer.echo(_render(note) + "\nTags: " + (", ".join(note.tags) or "none"))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def collect(ctx: typer.Context, note_id: str, name: str | None = typer.Argument(None), clear: bool = typer.Option(False, "--clear"), db: Path | None = typer.Option(None, "--db")) -> None:
    """Assign a note to a collection, or clear its collection."""
    try:
        if not name and not clear:
            _fail(ValueError("Provide a collection name or --clear."))
        note = set_collection(note_id, None if clear else name, db=_db_path(db, ctx))
        typer.echo(_render(note))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def collections(ctx: typer.Context, db: Path | None = typer.Option(None, "--db")) -> None:
    """List collections and tags."""
    try:
        database = _db_path(db, ctx)
        typer.echo("Collections: " + (", ".join(list_collections(db=database)) or "none"))
        typer.echo("Tags: " + (", ".join(list_tags(db=database)) or "none"))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)


@app.command()
def export(ctx: typer.Context, note_id: str | None = typer.Argument(None), all_notes: bool = typer.Option(False, "--all"), output: Path | None = typer.Option(None, "--output", "-o"), format: str = typer.Option("markdown", "--format", help="markdown or text"), db: Path | None = typer.Option(None, "--db")) -> None:
    """Export one note or all notes without overwriting files."""
    try:
        database = _db_path(db, ctx)
        if all_notes:
            if note_id:
                _fail(ValueError("Do not provide NOTE_ID with --all."))
            directory = output or Path.cwd() / "shiori-export"
            paths = export_all(directory, format=format, db=database)
            typer.echo(f"Exported {len(paths)} notes to {directory}")
        else:
            if not note_id:
                _fail(ValueError("Provide NOTE_ID or use --all."))
            extension = "md" if format == "markdown" else "txt" if format == "text" else None
            if extension is None:
                _fail(ValueError("Format must be markdown or text."))
            path = output or Path.cwd() / f"{note_id}.{extension}"
            typer.echo(f"Exported to {export_note(note_id, path, format=format, db=database)}")
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        _fail(exc)
