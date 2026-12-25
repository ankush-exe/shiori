# SHIORI architecture

## Boundaries

- `shiori/cli`: Typer commands for quick capture, hierarchy access, search, organization, and exports. The `shiori` entry point targets the command application.
- `shiori/tui`: a keyboard-only, two-panel Textual explorer and Markdown editor. Note creation and rename happen inline; search is opened on demand. The app starts Textual with mouse reporting disabled.
- `shiori/core`: shared note, tree, search, organization, and export operations.
- `shiori/db`: SQLite connections, legacy NOTCH database discovery and transactional, versioned migrations.
- `shiori/updater.py`: official release discovery and validation, installer-managed layout recognition, isolated environment staging, pointer activation, post-activation checks, and rollback. It does not import or open the database layer.
- `shiori/models.py`: immutable workspace, tree-node, and note records.

SQLite is the source of truth. The V1 note operations remain available and the CLI and TUI share those core services.

The TUI editor debounces changes and serializes asynchronous SQLite writes. Each edit advances a revision; if the editor changes while a write is in flight, the save loop writes the newer snapshot before marking the editor clean. Note navigation, panel navigation, manual save, and normal quit flush pending edits. Failed writes leave the editor dirty and surface an error/retry hint. Textual's `Unmount` event provides a best-effort final flush when the app is torn down externally; normal quit flushes before exiting. The editor-local select-all binding handles `Ctrl+A` and terminal-provided `Cmd+A`/`Meta+A` without installing a global shortcut. Mouse reporting stays disabled intentionally: mouse selection and context behavior are owned by the terminal and can differ by emulator/platform.

Both the explorer and note editor use one-cell scrollbars with a muted hidden state; scrolling makes the thumb visible briefly, then it fades back into the background after inactivity.

## V2 schema

- `workspaces`: workspace IDs, names, and timestamps. A new database starts with a `default` workspace. The simplified TUI opens that workspace, or the workspace containing a note opened directly by ID.
- `tree_nodes`: stable IDs, workspace IDs, nullable parent IDs, `folder` or `note` kind, title, sibling order, optional JSON metadata, and timestamps. A composite parent foreign key prevents cross-workspace references. Triggers prevent folders from being placed below notes and stop cycles.
- `notes`: Markdown payload, timestamps, pin state, and optional collection. Existing note IDs stay unchanged. Note titles are synchronized with the corresponding tree node.
- `tags`, `note_tags`, and `collections`: retained V1 organization tables.
- `notes_fts`: retained FTS5 title/content index, synchronized by triggers. Search can combine text with `tag:` and `collection:` filters; results include the full tree path.
- `schema_migrations`: applied versions and timestamps.

Folders can contain folders and notes. Notes can contain child notes, with no application-imposed nesting limit. Moving nodes is constrained to the current workspace. Deletion is restricted to leaf nodes: the application and database guards refuse to delete a node with children, preventing accidental subtree deletion. Node order is stored as a sibling `sort_order`.

## Migration and data safety

Migration 001 creates the V1 schema. Migration 002 transactionally creates the default workspace and tree table, then inserts one root note node for every existing note; the tree supports note parents and deep nesting. Migration 003 transactionally adds safe-delete guards. It leaves note IDs, Markdown, timestamps, tags, collections, pin state, FTS data, folders, metadata, and existing parent relationships in place. A migration error rolls back that migration; the application does not drop or replace a database. Databases with a newer schema are refused.

Foreign keys are enabled on each connection. Core mutations use SQLite transactions. The recursive path and descendant queries use CTEs, and the FTS query treats user terms as literal words rather than FTS operators.

## V1 functionality retained

Quick capture, note editing and viewing, tags, collections, pinning, literal FTS search, Markdown/text exports, and direct CLI commands remain. The TUI focuses on note-first tree navigation, inline note operations, editor changes, breadcrumbs, and on-demand hierarchy-wide search. `n` creates a root note; `s` creates a subnote under the selected note; Escape opens its immediate parent or returns to the explorer at the root. Search supports `tag:NAME` and `collection:NAME` filters. Export behavior continues to refuse overwriting existing files.

The TUI registers Shiori Classic, Kanagawa Wave, Dracula, Nord, Catppuccin Mocha, Tokyo Night, and Gruvbox Dark as Textual themes. Shiori Classic is the default unless a theme preference is saved. Kanagawa supports Auto, Transparent, and Solid backgrounds; Auto uses terminal-default surfaces only when a compatible terminal is detected and otherwise selects the Kanagawa solid background. Other themes retain their own opaque palettes. SHIORI does not control terminal opacity, blur, or font families. Editor soft-wrap and line-number preferences are stored in UI configuration.

## Current scope

SHIORI is local-first and stores one or more workspaces in a user-selected SQLite file. It does not implement sync, accounts, collaboration, plugins, tasks, or network services. The NOTCH-to-SHIORI identity change preserves the existing `notch.db` file and does not move user data. When both legacy and new default locations contain a database, the resolver stops and asks the user to select one with `--db PATH`.

## Updating

`shiori update` recognizes only the official installer-managed POSIX or Windows layouts and verifies that the running package and Python environment belong to the active managed version. It requires the legacy managed-install marker, the expected managed launcher, a valid active pointer, and a working launcher version check. Release discovery uses the GitHub Releases API first. Confirmed rate limits (429 or 403 with rate-limit evidence), server errors, and network failures fall back to the official HTTPS `/releases/latest` page; the code validates only the final URL and stable tag and never parses page HTML. API 403 responses without rate-limit evidence, 404s, and malformed successful metadata remain errors. Release assets are then built from the validated tag and exact official repository URL. It compares stable semantic versions, validates release metadata and the SHA256 manifest, then acquires the same per-user operating system lock as both installers. POSIX uses `flock`; Windows uses a one-byte file lock. The operating system releases either lock when its process exits, so no PID file or stale-lock guessing is needed. The updater stages a new isolated environment, then atomically replaces the POSIX symlink or Windows pointer file. The actual launcher must pass `--version` and `--help`; otherwise the updater restores the previous pointer and verifies the previous version. Old environments are retained. The checksum manifest comes from the same GitHub release as the archive and is not an independent signature. The two standalone installers implement the same discovery policy using Python's standard-library HTTPS client, keeping behavior consistent across PowerShell editions and POSIX hosts.

The update path intentionally does not import the database module. Its health checks use only `--version` and `--help`, so they do not initialize or migrate the user's database or modify configuration.
