---
title: "Contributor Start Here"
description: "Live work queues across every subsystem, with unclaimed (-linked:pr) issues separated from work that already has an open PR, plus how to claim and land a pull request."
---

This dashboard routes contributors to the highest-signal work queues in **The Harness & Ghost Bot**. Every row separates **unclaimed work** (`-linked:pr`) from work that already has an open PR (`linked:pr`) so you never duplicate someone else's effort.

- Community chat & real-time coordination: [Discord](https://discord.gg/JbxU88aZyZ) · [WeChat](https://agent.lmms-lab.com/wechat/?lang=zh) · [QQ](https://agent.lmms-lab.com/qq/?lang=zh)
- Design alignment & proposals: [GitHub Discussions](https://github.com/EvolvingLMMs-Lab/the-harness/discussions)

## 1. Quick-start queues

| Queue | All | Has PR | Unclaimed (pick here) | What belongs here |
| --- | --- | --- | --- | --- |
| Open for contribution | [all](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22open-for-contribution%22) | [linked PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22open-for-contribution%22) | [unclaimed](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22open-for-contribution%22) | Scoped ecosystem, product, docs, and cookbook issues ready to discuss and claim. |
| Channel & Space integrations | [all](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22channel-request%22) | [linked PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22channel-request%22) | [unclaimed](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22channel-request%22) | New chat channels (Slack, DingTalk, Matrix, etc.) and external Spaces (Email, etc.). Telegram, Discord, Feishu, and QQ are already shipped. |
| Ready for dev | [all](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22ready-for-dev%22) | [linked PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22ready-for-dev%22) | [unclaimed](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22ready-for-dev%22) | Triaged bugs and scoped enhancements whose design is already approved. |
| Open RFCs (`needs-rfc`) | [all](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22needs-rfc%22) | [linked PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22needs-rfc%22) | [unclaimed](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22needs-rfc%22) | Core architecture discussions: comment on design before writing code. |

## 2. Active ecosystem & product tracks

- **New Channels & Spaces**: Slack Socket Mode (#695), DingTalk Stream Mode (#696), Matrix (#697), IMAP/SMTP Email Space (#698)
- **Desktop App & CI**: Skill Tree Git timeline drawer + SVG/PNG export (#694, tracking #627)
- **Examples & Cookbook**: Growing Behavior Tree & skill cookbook examples (#693)
- **Multi-language (i18n, #651)**: README community translations (#653), Docs community locale fallback & website dictionary (#654)
- **Core / Host**: Unified login-shell PATH hydration (#534)

## 3. By subsystem

| Area | Path | Unclaimed issues |
| --- | --- | --- |
| Core runtime, CLI, SDK | `src/harness/` | [unclaimed `area:core`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Acore%22) |
| Ghost Bot runtime, BT, memory, Commons | `packages/agent/` | [unclaimed `area:agent`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Aagent%22) |
| Desktop Web UI & Tauri shell | `packages/app/` | [unclaimed `area:app`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Aapp%22) |
| Terminal TUI | `src/harness/tui/` | [unclaimed `area:tui`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Atui%22) |
| Channels, Spaces & Packages | `packages/` | [unclaimed `area:packages`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Apackages%22) |
| L4 Safety & Security | `src/harness/runtime/safety/`, `packages/agent/` | [unclaimed `area:security`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Asecurity%22) |
| Docs & Translations | `docs/` | [unclaimed `area:docs`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Adocs%22) |
| CI, Tests & Packaging | `.github/`, `tools/`, `tests/` | [unclaimed `area:ci`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Aci%22) |

## 4. Claiming & landing a PR

1. **First-time contributors: comment and get assigned first.** Check `-linked:pr`, comment on the issue with a brief summary of your approach (in your own words), and wait for a maintainer to **assign** you before opening a PR. First-time contributors may keep at most **1 open PR** at a time. Returning contributors with merged commits are exempt from the assignment gate.
2. **Set up locally (3 minutes)**:
   ```bash
   git clone https://github.com/EvolvingLMMs-Lab/the-harness && cd the-harness
   pip install -e ".[dev]"
   the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
   ```
3. **Verify locally with the exact same runner CI uses**:
   ```bash
   python tools/dev_check.py
   ```
4. **Open one focused PR**: reference `Fixes #<issue>`, include verifiable local test output, add a `changes/<slug>.md` note (omit for docs/tests/CI-only PRs), and disclose any AI coding assistance after reviewing and understanding every changed line yourself.

> **Quality & anti-slop bar**: AI tools are welcome when guided by an owner who reviews every line. Slop—plausible-sounding but untested changes, invented failure modes, or re-stating the issue as "done"—is not. Link a concrete reproducer or test output, not a summary.
