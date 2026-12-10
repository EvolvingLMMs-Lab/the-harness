---
title: "Understand the architecture"
description: "How the four-layer runtime, modular packages, public SDK boundary, and multi-surface frontends fit together."
---

The Harness separates a small, standard-library Python core from modular capability packages so contributors can extend one area without breaking the rest of the system.

## Four-layer runtime

Every task and resident agent runs across four cooperating layers, coordinated by the tick and enforced at the environment boundary:

| Layer | Responsibility |
| --- | --- |
| **Language model** | On-demand reasoning, planning, open-ended work, authoring skills, and evolving the Growing Behavior Tree. |
| **Programs and learned policies** | Self-tested local skills and bounded programs that execute recurring work without calling the model. |
| **Reactive layer** | Always-on, Git-backed Growing Behavior Tree routing incoming events, context assembly, and reflexes at zero token cost. |
| **Safety layer** | Hard boundary enforcement for place capabilities, explicit owner approvals, daily budget caps, desktop yield, and secret/input isolation. |

## Core and package boundary

```text
Desktop App  ·  Terminal TUI  ·  CLI  ·  MCP / ACP
                       │
         Core Runtime & Public SDK (harness.sdk)
                       │
   ┌───────────────────┼───────────────────┐
   ▼                   ▼                   ▼
Ghost Bot Agent   Environments        Channels & Spaces
(identity, BT,    (workspace,         (QQ, GitHub, Watch,
memory, Commons)   browser, computer)  community packages)
```

- **Minimal core**: The core runtime depends only on Python 3.11+ standard library and the Agent Space Protocol SDK (`agent-space-protocol`). Heavy runtime dependencies belong inside packages or worker environments.
- **Public SDK contract**: Packages import The Harness strictly through `harness.sdk`. Validate any package with `python tools/check.py <name>`.
- **Single source of truth for settings**: Settings metadata (global vs. identity scope, bilingual labels, widget hints, advanced folding) is declared once and consumed identically by the Desktop App, Terminal TUI, and CLI.

## Where to extend

| Goal | Recommended surface | Guide |
| --- | --- | --- |
| Add a new chat service (Telegram, Discord, Slack, Feishu) | Declarative ASP channel package | [Write a chat channel](/docs/extend/channels/) |
| Connect external tools or notifications | ASP space or MCP server | [Write a package](/docs/extend/packages/) |
| Add reusable agent capabilities | Skill or Agent Skill | [Write a skill](/docs/extend/skills/) |
| Support a new execution environment | Embodiment + worker package | [Add an environment](/docs/extend/environments/) |

To start in five minutes, copy `examples/minimal-package` or `examples/minimal-channel` from the repository and run `python tools/check.py` against your copy.
