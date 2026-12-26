# Development conventions

## Project positioning & philosophy

This repository builds **Ghost Bot** (an open-source autonomous agent with its own persistent identity, memory, calendar, skills, and Git-backed Behavior Tree) on top of **The Harness** (a minimal stdlib Python runtime, pluggable packages, and desktop/terminal/CLI/ACP/MCP surfaces).

- **Give freedom back to the agent.** Provide small, world-agnostic primitives and a rock-solid L4 safety, privacy, and approval boundary at the environment edge—not hardcoded human priors, hidden patrol timers, or prompt scripts. Inside its authorized scope, let the agent work comfortably, grow its own Behavior Tree reflexes, and crystallize tested skills.

## Repository map

| Path | Owns |
|---|---|
| `src/harness/` | Standard-library Python 3.11 core: runtime, task loop, SDK (`harness.sdk`), settings SSOT (`settings.py`), CLI, and terminal TUI. |
| `packages/agent/` | Ghost Bot: resident life, Git-backed Behavior Tree, memory, intentions, calendar, learning library, Commons, and approvals. |
| `packages/app/` | Desktop web UI (`ui/static/js/*.mjs`, tests `*.test.mjs`) and Tauri shell (`shell/`). |
| `packages/external-agents/` | ACP and external coding agent adapters (Claude Code, Codex, Cursor, Gemini, Antigravity). |
| `packages/workspace/` | Project files and processes inside a bound working directory. |
| `packages/computer/` | Desktop and background display control, window tools, and desktop yield. |
| `packages/browser/` | Background browser search and web interaction. |
| `packages/eval/` | Benchmark runner, experiment configs, locks, and evaluation workflows. |
| `docs/` | Astro Starlight documentation site (`docs/src/content/docs/`, EN + ZH). |
| `changes/` | Unreleased change notes compiled into versions and changelogs on release. |

## Five engineering principles

1. **Benchmark established standards first.** Before designing a feature, workflow, or UI, study established desktop applications, developer tools, and official platform or protocol specifications instead of inventing ad-hoc patterns.
2. **First-principles, minimal shared architecture.** Design bottom-up around the smallest clean abstraction that covers the widest set of real use cases. Avoid bolted-on workarounds, special-case patches, or per-page copies.
3. **High-leverage regression and contract tests.** Every behavior change, architectural invariant, and bug fix ships with targeted tests covering the intended path, boundaries, and failure modes (a bug test must fail before the fix and pass after).
4. **Real end-to-end verification.** Verify user-facing work against real runtimes—rendered light and dark themes in a real browser/webview for GUI changes, live interactive views for TUI changes, and real task runs for runtime changes—not mocks or static assumptions.
5. **Project-wide consistency (single source of truth).** Declare shared schemas, navigation catalogs, formatting rules, and UI primitives once and consume them across desktop GUI, terminal TUI, and CLI. Lock cross-frontend parity with contract tests.

## Interface text

What the app, the terminal chat, and the command line show is the thing and its state, the way established developer tools show it. This holds for every frontend and both languages.

- A row, menu item, button, heading, or dialog carries a name, value, status, or count—no sentences explaining what the thing is for, how it works underneath, or reassuring the user that it is safe or free. Compare with Claude/Codex desktop, Claude Code, VS Code, and Zed, and write no more than they do.
- A second line under a name only disambiguates or states status (a path, an id, "not signed in", "3 chats"). Never explain what the thing is.
- No introductory paragraphs on pages or dialogs, no note paragraphs under forms, and no explanatory empty states: an empty list simply says it is empty.
- State what an action costs or cannot undo in one sentence at confirmation. Errors state what failed and what to do. Fields use placeholders only when the format is not obvious. Keep a one-line setting description only when the name alone does not say what it changes.

Before finishing a change to the desktop interface, follow [.claude/skills/ui-review/SKILL.md](.claude/skills/ui-review/SKILL.md).

## Cross-frontend consistency (SSOT)

- Settings metadata (`global` vs `identity` scope, page placement, bilingual labels, widget hints, advanced folding) is declared once in `src/harness/settings.py` (and package `settings.toml`) and consumed by the desktop app, terminal chat (`/settings`, `/usage`, `/agent`), and CLI. Do not duplicate page or key registries across frontends.
- Shared concepts (identity switcher, model labels, step rendering, duration/cost formatting, dialogs, empty states) live in one shared module per frontend with the same mental model across GUI and TUI. Verify both light and dark themes in the app and the corresponding TUI view.

## Four-layer architecture in documentation

Keep the four-layer structure and its diagram in both English and Chinese: **language model**, **programs and learned policies**, **reactive layer**, **safety layer**. Use technical names without human-body metaphors. The tick coordinates these layers; the worker enforces safety at the environment boundary. Do not flatten the four-layer model into a list of implementation components.

## Code and release notes

- Keep `src/harness` standard-library Python 3.11 at import; heavy dependencies live in packages, worker processes, or service environments. Packages import The Harness only through `harness.sdk`.
- Document every configuration key read by code in the dictionary next to its validator, and keep API keys and secrets in environment variables, never in files.
- A pull request changes no version and no changelog. For user-visible code changes, add `changes/<slug>.md` (`minor` for new capabilities or behavior changes, `patch` for fixes; empty header `---`/`---` for internal code refactors) and validate with `python tools/release.py check-pr --base origin/main`. Docs, tests, and CI-only PRs need no change note.
- One topic per pull request; a multi-step change is one PR with one commit per step.
- Preserve original observations, action receipts, and errors in traces. Never weaken L4 safety, privacy, or approval boundaries, and never commit credentials, checkpoints, environments, or run artifacts.
- See [packages/eval/README.md](packages/eval/README.md) for benchmark and policy-evaluation conventions (`configs/default.toml`, ablations, locks, layouts, robotics/motion rules, and pinned worker environments).

## Testing and PR readiness

Follow [docs/TESTING.md](docs/TESTING.md) and match `.github/workflows/checks.yml`:

- **Lint**: `python -m ruff check --isolated --select E9,F63,F7 src tests`
- **Core & recovery tests**: targeted `python -m unittest discover -s tests -p <file>.py` (e.g. `test_packages.py`, `test_cli.py`, `test_model_attribution.py`, `test_*_recovery.py`, `test_release_notes.py`)
- **Desktop app frontend JS**: `node --test packages/app/ui/static/js/*.test.mjs`
- **Agent & Commons contracts**: run with worktree `PYTHONPATH` so imports resolve to the current checkout rather than an editable install elsewhere:
  `PYTHONPATH=src:packages/agent:packages/external-agents:packages/workspace:tests python -m unittest -v test_commons_ergonomics_and_safety test_memory_usage_stats test_memory_full_consolidation_deadlock test_commons_room_read_position test_handoff_silent_delivery_receipt test_unified_self_last_mile_live_visibility test_unified_self_continuity test_commons_unicode_room_creation test_commons_room_and_message_mgmt` (use `;` instead of `:` on Windows)
- **Terminal TUI**: `python -m unittest discover -s tests -p 'test_tui_*.py'`
- **Release notes & versions**: `python tools/release.py check-pr --base origin/main`

Run the checks affected by your change; do not run the full suite blindly. Add meaningful regression or contract tests for behavior changes and fixes (failing before the fix, passing after); prose-only changes need no new tests. A skip does not validate changed behavior—prepare the environment or report the gap honestly, and record what actually ran in the PR description.
