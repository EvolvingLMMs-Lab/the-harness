---
external-agents: minor
core: patch
app: patch
---

- Prefer a newer locally installed `codex` CLI via `CODEX_PATH` when launching `codex-acp` so newly released Codex models appear without waiting on `codex-acp`'s bundled `@openai/codex` dependency (while keeping explicit `CODEX_PATH`, standalone installs, and newer bundled copies untouched).
- Add ACP Registry adapter updates across CLI (`the-harness agents update <id>`), API (`POST /api/app/acp` `action="update"`), Desktop Connectors UI, and TUI, exposing `installed_version` and `update_available`.
- Auto-invalidate cached ACP model catalogs and warm probe sessions when an adapter or local Codex binary changes, and add a `Refresh` button in the model catalog dialog.
