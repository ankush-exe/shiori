# Changelog

## 0.5.0

- Add a welcome screen with the `栞` identity; Start and Escape both open the existing Notes explorer.
- Add Dracula, Nord, Catppuccin Mocha, Tokyo Night, and Gruvbox Dark while retaining Shiori Classic and Kanagawa Wave.
- Add Kanagawa Auto, Transparent, and Solid background modes with a solid fallback for terminals where transparent output is not known to work.
- Keep editor soft-wrap and line-number controls in the Editor section; remove terminal-font controls SHIORI cannot enforce.
- Capture live editor values before manual saves and note switches so queued Textual change events do not lose edits.
- Make notes the primary hierarchy and support notes nested under other notes.
- Add `s` to create a child note, keep `n` root-only, and use Escape to return to a parent note.
- Show the current note breadcrumb and preserve tree expansion and selection during navigation.
- Remove folder creation from the TUI and CLI while keeping existing folders available.
- Add transactional migration 003 for note hierarchy and safe deletion guards. Deleting a parent with children is refused.
- Keep Shiori Classic as the default for fresh installs and preserve saved theme preferences.

## 0.4.3

- See the v0.4.3 release history for prior changes.
