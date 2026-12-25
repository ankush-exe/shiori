# SHIORI 栞

**Your thoughts. Never lost.**

A keyboard-first terminal notebook for capturing, organizing and retrieving personal notes. Notes can contain notes at any practical depth; existing folders remain available for compatibility. SHIORI keeps Markdown, tags, collections and pins in a local SQLite database. The two-pane Textual interface and CLI use the same core services.

## Requirements and platform targets

- SHIORI 0.5.0 requires Python 3.11 or newer (`requires-python = ">=3.11"`) with SQLite FTS5 enabled.
- SQLite must have FTS5 enabled; the application checks it while initializing the database.
- `install.sh` targets macOS, Linux and WSL. `install.ps1` targets Windows PowerShell 5.1 and 7. CI includes architecture-specific macOS checks, Windows PowerShell edition checks, and disposable Linux distribution installer jobs. WSL2 remains a manual host test.

## Install

On macOS, Linux or WSL, install or update the latest stable release with:

```sh
curl -fsSL https://raw.githubusercontent.com/ankush-exe/shiori/main/install.sh | bash
```

The POSIX installer requires `curl`, `mktemp`, Python 3.11 or newer, and a Python build with SQLite FTS5 enabled. It checks these requirements before activating SHIORI. No OS package manager is invoked; install the prerequisites using your system's normal method. `install.sh` supports macOS, Linux and WSL. Apple Silicon and Intel Macs use the Python interpreter available on PATH (or `SHIORI_PYTHON`); ensure it matches the host architecture. In Windows, use Windows PowerShell 5.1 or PowerShell 7 with Python 3.11+ and SQLite FTS5:

```powershell
irm https://raw.githubusercontent.com/ankush-exe/shiori/main/install.ps1 | iex
```

The installers use an isolated environment in a user-owned directory and do not require administrator privileges. They first validate stable GitHub release API metadata. If the API is rate limited (HTTP 429 or a 403 with rate-limit evidence) or unavailable, they follow the official HTTPS `/releases/latest` redirect and accept only a stable semantic-version tag at the exact SHIORI repository URL. They do not parse the page body. The archive and SHA256SUMS are then fetched from the official release URL and validated for checksum, package identity, and version before activation. The checksum manifest is published alongside the archive and does not independently authenticate GitHub release metadata. On macOS/Linux/WSL, the launcher is in `~/.local/bin`; Windows uses `%USERPROFILE%\.local\bin`. Open a new terminal if the installer added that directory to PATH.

The installer requires internet access to `api.github.com` and `github.com`. If both the API and official release page are unavailable, check network filtering, TLS inspection, or a temporary GitHub outage and retry. HTTP 403 responses without rate-limit evidence are reported as access failures and are not treated as a rate limit. On Linux, installation requires a Python distribution that supplies `venv`, pip, and SQLite FTS5. The Linux CI workflow tests Ubuntu LTS, Debian stable, Fedora, Arch Linux, Linux Mint, and Alpine in clean containers. Alpine is supported only if its container job confirms the required standard-library `venv` behavior, pip, and FTS5; a failing Alpine job means it remains unsupported. WSL2 installation uses the Linux path and requires manual verification on a Windows host.

On POSIX systems, set `SHIORI_PYTHON=/path/to/python3.11` to select an interpreter. On Windows, the installer searches the Python launcher and user-installed Python commands for version 3.11 or newer. After installation, open a terminal and verify the command, then launch SHIORI:

```sh
shiori --version
shiori
```

### Update SHIORI

The native updater supports installations created by the official installers. It selects the latest stable GitHub release and compares semantic versions, so it will not downgrade or reinstall the same version.

```sh
shiori update          # show the update and ask before installing
shiori update --check  # check only; no download or installation
shiori update --yes    # update without prompting
```

After confirmation, SHIORI validates the release metadata, official asset URLs, archive structure, package identity/version, and SHA256 checksum. It installs into a separate environment, verifies dependencies and SQLite FTS5, switches the managed version pointer, and checks the actual launcher with `--version` and harmless `--help`. If post-switch verification fails, it restores the previous pointer and verifies the old version. Installers and the native updater share an operating system lock; if another operation is active, wait for it to finish and retry. The lock is released automatically when its process exits. Existing environments are retained.

The updater does not manage pip, editable, manually-created virtualenv, or otherwise unmanaged installations. If it cannot match the official managed marker, launcher, active pointer, and running environment, it refuses to guess; run the official installer command above to repair or update such an installation. Re-running the installer also updates the latest stable release. To uninstall, remove the launcher as described in [Uninstall](#uninstall); installed environments and notes are retained.

The release must contain `shiori-<version>.tar.gz` and `SHA256SUMS`. The checksum manifest is downloaded from the same GitHub release as the archive; it detects archive corruption or mismatch but does not independently authenticate release metadata. Existing NOTCH managed environments are retained, and unsuccessful staging leaves the previous active environment available.

The legacy `v0.2.0` NOTCH release is rejected because its archive and package identity do not match SHIORI. SHIORI releases require a matching `shiori-<version>.tar.gz` archive and `SHA256SUMS`.

## Upgrade from NOTCH

Install SHIORI with the command above. Existing notes remain available through SHIORI after upgrade. The installer and native updater keep old version environments and do not move, overwrite, initialize, or delete the database.

The legacy database filename remains `notch.db`. If a database is found at the previous NOTCH path, SHIORI continues using it. If both the old NOTCH path and new SHIORI path contain database files, startup stops and prints both locations; select one explicitly with `--db PATH`. It will not pick a database or merge files automatically. Schema migrations remain transactional.

## Install for development

On macOS, Linux or WSL:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -c requirements-dev.lock build setuptools -e '.[dev]'
```

In Windows PowerShell, from the repository root:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -c requirements-dev.lock build setuptools -e ".[dev]"
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal, then activate the environment. The setting applies only to the current process. Run `python -m pytest` for the tests and `python -m build` for the package build.

## CLI

```sh
shiori add "Learn Docker networking"
shiori add --title "React hooks" --content "Study useEffect and useMemo"
shiori add "Programming"
shiori add "Python" --parent NOTE_ID
shiori list
shiori search "docker networking tag:work"
shiori open NOTE_ID
shiori edit NOTE_ID --title "New title" --content "Updated Markdown"
shiori delete NOTE_ID                 # asks for confirmation
shiori pin NOTE_ID
shiori unpin NOTE_ID
shiori export NOTE_ID --format markdown --output ./note.md
shiori --help
shiori --version
```

`shiori edit NOTE_ID` without field options opens the note in the TUI editor. Noninteractive deletion requires `--yes`. Add tags and collections with `shiori tag NOTE_ID work` and `shiori collect NOTE_ID projects`; list names with `shiori collections`. Filter with `shiori list --tag work` or `shiori list --collection projects`. Search supports `tag:NAME` and `collection:NAME` filters. Export refuses to overwrite existing files.

Pass `--db PATH` to select a database explicitly, for example `shiori list --db ./scratch.db`.

## TUI keys

The TUI keeps a two-pane note explorer and Markdown editor. Mouse input is disabled. Notes form the primary hierarchy; legacy folders remain visible and their data is preserved.

- `j` / `k` or arrows: move through visible tree items; `gg` / `G`: first / last item
- `h`: collapse an expanded item or move to its parent; `l`: expand or move into a child
- `Enter`: open the selected note or expand/collapse a node
- `n`: create a root-level note, regardless of the current selection
- `s`: create a subnote under the selected/open note; the new note opens in the editor
- `Esc`: return from a subnote to its immediate parent; at a root note, return focus to the explorer
- `r`: rename inline. Enter confirms and Esc cancels.
- `d`: request deletion; items with children must be emptied first, so child notes are never silently deleted
- `/`: search all notes; Enter shows results and Esc clears search
- `Tab`: switch between explorer and editor; `Shift+Tab` in the editor focuses the title
- `Ctrl+S`: save editor changes; `q`: quit

Editor changes are saved automatically after a short pause in typing. Switching notes, leaving the editor, and quitting also flush pending changes. `Ctrl+S` remains available to save immediately. If SQLite reports a save error, the draft remains in the editor and the status line offers a retry; it is not discarded silently. `Cmd+A`/`Ctrl+A` selects all text when the Markdown editor is focused. SHIORI leaves terminal mouse reporting disabled, so trackpad selection and right-click behavior remain controlled by the terminal emulator; these interactions vary between terminals.

Explorer shortcuts stay inactive while typing in the title or Markdown content. A breadcrumb above the editor shows the current note path. Parent notes show an expansion marker and children are indented; expanded state and selection are retained while navigating.

## Themes and terminal transparency

Shiori Classic is the default theme for new installations. Kanagawa Wave, Dracula, Nord, Catppuccin Mocha, Tokyo Night, and Gruvbox Dark are also available from the welcome screen. SHIORI keeps an explicitly selected theme in the UI config, so existing choices remain active across launches. Kanagawa offers Auto, Transparent, and Solid background modes; Auto uses terminal-default surfaces only for detected compatible terminals and otherwise uses its solid palette. SHIORI does not emulate alpha transparency with a dark color or change terminal opacity or blur.

## Welcome screen and typography

Interactive terminal launches show the `栞` logo with a brief one-time reveal. The Editor section can toggle editor soft wrapping and line numbers. SHIORI uses the font selected by your terminal emulator and cannot change Ghostty's font family. If `栞` appears as a missing-glyph box, choose a terminal font with Japanese glyph coverage. `shiori --no-animation` skips the logo reveal for one launch; for the editor use `shiori --no-animation edit NOTE_ID`. To disable it persistently, set this in the user configuration file:

```toml
[ui]
animation = false
```

The theme can also be set there with `theme = "Kanagawa Wave"` or `theme = "Shiori Classic"` under `[ui]`. Editor wrapping and line numbers are stored as `editor_soft_wrap = true`/`false` and `editor_line_numbers = true`/`false`.

The file is `~/Library/Application Support/shiori/config.toml` on macOS, `%APPDATA%\shiori\config.toml` on Windows, and `$XDG_CONFIG_HOME/shiori/config.toml` (default `~/.config/shiori/config.toml`) on Linux and WSL. `SHIORI_NO_ANIMATION=1` also disables it for a process. Non-TTY, `TERM=dumb`, non-UTF-8, and headless launches skip the animation. It adds no wait to commands such as `--help`, `--version`, `add`, or `search`. The terminal's configured font supplies Japanese glyph fallback for the workspace title.

## Database locations

SHIORI stores notes in a local SQLite database outside the source tree. Default data directories are:

| Platform | Default data directory |
| --- | --- |
| macOS | `~/Library/Application Support/SHIORI/` |
| Windows | `%APPDATA%\SHIORI\` |
| Linux / WSL | `$XDG_DATA_HOME/shiori/` or `~/.local/share/shiori/` |

SHIORI preserves compatibility with existing databases and continues using previously supported database locations when applicable. Existing databases are not moved, overwritten, or deleted automatically. If more than one supported default database is found, SHIORI stops and requires you to select one explicitly with `--db PATH`. Schema migrations are transactional. Migration 003 adds safe-delete guards in place; it preserves note IDs, folders, metadata and existing relationships.

## Uninstall

To remove the command launcher without touching existing application environments, databases or notes, run this on macOS/Linux/WSL:

```sh
rm -f "$HOME/.local/bin/shiori"
```

On Windows PowerShell:

```powershell
Remove-Item "$HOME\.local\bin\shiori.cmd" -ErrorAction SilentlyContinue
```

Existing application environments and database files are retained. Remove database files separately only when you intend to permanently delete your notes. Remove the installer-managed PATH entry only if no other commands use that directory.

## Platform verification

CI runs automated tests on Apple Silicon and Intel macOS runners, Ubuntu, and Windows with Python 3.11–3.13. Additional jobs test PowerShell 5.1 and 7 and install SHIORI in clean Ubuntu LTS, Debian stable, Fedora, Arch, Linux Mint, and Alpine containers. The standard Apple Silicon runner is M1-class hardware; later M-series chips are not individually covered. Windows jobs use GitHub-hosted Windows Server, so Windows 10/11 client versions still need host validation. WSL2 cannot currently run as a GitHub-hosted runner; use the manual procedure below. CI coverage does not replace testing on every shell, filesystem, Apple Silicon generation, or WSL configuration.

For WSL2 manual verification, use a clean Windows 10/11 host with WSL2 and Ubuntu installed. Inside the Ubuntu shell, confirm `python3 -c 'import sqlite3; sqlite3.connect(":memory:").execute("create virtual table f using fts5(x)")'`, install `curl` and `mktemp` if needed, run the POSIX installer, check `shiori --version` and `shiori --help`, rerun the installer to exercise update behavior, and verify an existing file under `~/.local/share/shiori` remains unchanged.

For Windows 10/11 client verification, run both Windows PowerShell 5.1 and PowerShell 7 in a disposable user profile. Install Python 3.11 or newer with SQLite FTS5, run `install.ps1`, verify `shiori --version` and `shiori --help`, rerun the installer, confirm the star request appears only on the first install, and confirm an existing file in `%APPDATA%\SHIORI` remains unchanged.

## Tests and architecture

```sh
python -m pytest
python -m build
```

The suite covers database migrations and rollback, hierarchy operations, filtered FTS search, CLI behavior, and keyboard-driven TUI flows. See [docs/architecture.md](docs/architecture.md) for module boundaries and schema details.

## License

SHIORI is licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
