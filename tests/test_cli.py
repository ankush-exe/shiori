from typer.testing import CliRunner

from shiori.cli.commands import app
from shiori.cli import commands


def test_cli_capture_search_pin_open_export_and_delete(db, tmp_path):
    runner = CliRunner()
    option = ["--db", str(db.path)]
    created = runner.invoke(app, ["add", "Learn Docker", "--content", "networking basics", *option])
    assert created.exit_code == 0, created.output
    note_id = created.output.split()[1]
    assert runner.invoke(app, ["search", "networking", *option]).exit_code == 0
    assert runner.invoke(app, ["pin", note_id, *option]).exit_code == 0
    assert "Learn Docker" in runner.invoke(app, ["open", note_id, *option]).output
    destination = tmp_path / "export.md"
    exported = runner.invoke(app, ["export", note_id, "--output", str(destination), *option])
    assert exported.exit_code == 0, exported.output
    assert destination.exists()
    assert runner.invoke(app, ["delete", note_id, "--yes", *option]).exit_code == 0


def test_cli_noninteractive_validation(db):
    runner = CliRunner()
    result = runner.invoke(app, ["add", "--db", str(db.path)])
    assert result.exit_code != 0
    assert "Provide text" in result.output


def test_cli_organization_filters_edit_and_bulk_export(db, tmp_path):
    runner = CliRunner()
    option = ["--db", str(db.path)]
    created = runner.invoke(app, ["add", "--title", "CLI note", "--content", "a body", *option])
    assert created.exit_code == 0, created.output
    note_id = created.output.split()[1]
    assert runner.invoke(app, ["tag", note_id, "work", *option]).exit_code == 0
    assert runner.invoke(app, ["collect", note_id, "projects", *option]).exit_code == 0
    listed = runner.invoke(app, ["list", "--tag", "WORK", *option])
    assert listed.exit_code == 0 and "CLI note" in listed.output
    assert runner.invoke(app, ["collections", *option]).exit_code == 0
    assert runner.invoke(app, ["edit", note_id, "--content", "changed", *option]).exit_code == 0
    assert "changed" in runner.invoke(app, ["open", note_id, *option]).output
    exported = runner.invoke(app, ["export", "--all", "--output", str(tmp_path / "bulk"), *option])
    assert exported.exit_code == 0, exported.output
    assert list((tmp_path / "bulk").glob("*.md"))


def test_cli_version():
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "shiori 0.5.0" in result.output


def test_update_command_options(monkeypatch):
    calls = []
    monkeypatch.setattr(commands, "run_update", lambda **kwargs: calls.append(kwargs) or "check result")
    runner = CliRunner()
    checked = runner.invoke(app, ["update", "--check"])
    assert checked.exit_code == 0 and checked.output.strip() == "check result"
    assert calls[-1]["check"] is True and calls[-1]["yes"] is False
    automatic = runner.invoke(app, ["update", "--yes"])
    assert automatic.exit_code == 0
    assert calls[-1]["yes"] is True and callable(calls[-1]["confirm"])


def test_global_database_option_applies_to_subcommands(db):
    runner = CliRunner()
    created = runner.invoke(app, ["--db", str(db.path), "add", "Global path"])
    assert created.exit_code == 0, created.output
    assert "Global path" in runner.invoke(app, ["--db", str(db.path), "list"]).output


def test_cli_can_build_hierarchy_and_filter_search(db):
    runner = CliRunner()
    option = ["--db", str(db.path)]
    root = runner.invoke(app, ["add", "Computer Science", *option])
    assert root.exit_code == 0, root.output
    root_id = root.output.split()[1]
    created_note = runner.invoke(app, ["add", "Python", "--parent", root_id, "--content", "Decorators", "--tag", "study", *option])
    assert created_note.exit_code == 0, created_note.output
    note_id = created_note.output.split()[1]
    result = runner.invoke(app, ["search", "decorators tag:study", *option])
    assert result.exit_code == 0, result.output
    assert "Computer Science / Python" in result.output
    assert note_id in result.output


def test_cli_does_not_offer_folder_creation(db):
    result = CliRunner().invoke(app, ["--db", str(db.path), "folder", "Legacy"])
    assert result.exit_code != 0
    assert "No such command" in result.output
