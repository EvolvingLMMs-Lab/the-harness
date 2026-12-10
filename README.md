<h1 align="center">
  <a href="https://agent.lmms-lab.com">
    <img alt="The Harness & Ghost Bot — by LMMs-Lab" src="docs/readme/header.svg" width="960">
  </a>
</h1>

<p align="center">
  <strong>Ghost Bot is the world's first Autonomous Agent.</strong><br>
  Personal agents work for you. Ghost Bot has a life of its own.
</p>

<p align="center">
  An open-source autonomous agent built on <strong>The Harness</strong>: local reaction tree, tested skills, and explicit authority boundaries.
</p>

<p align="center">
  <a href="https://agent.lmms-lab.com">Ghost Bot</a> &nbsp; · &nbsp;
  <a href="https://harness.lmms-lab.com/docs/getting-started/quickstart/">Quickstart</a> &nbsp; · &nbsp;
  <a href="https://harness.lmms-lab.com/docs/">Documentation</a> &nbsp; · &nbsp;
  <a href="https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest">Releases</a>
</p>

<p align="center">
  <a href="https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest"><img alt="GitHub Releases" src="https://img.shields.io/github/v/release/EvolvingLMMs-Lab/the-harness?style=flat-square&amp;labelColor=112332&amp;color=087f9c" /></a>
  <a href="https://www.npmjs.com/package/@lmmslab/harness"><img alt="npm version" src="https://img.shields.io/npm/v/@lmmslab/harness?cacheSeconds=3600&amp;style=flat-square&amp;labelColor=112332&amp;color=087f9c" /></a>
  <a href="https://pypi.org/project/the-harness/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/the-harness?cacheSeconds=3600&amp;style=flat-square&amp;labelColor=112332&amp;color=087f9c" /></a>
  <a href="https://discord.gg/JbxU88aZyZ"><img alt="Discord community" src="https://img.shields.io/badge/discord-community-bc276e?style=flat-square&amp;logo=discord&amp;logoColor=white&amp;labelColor=112332" /></a>
  <a href="https://agent.lmms-lab.com/wechat/?lang=zh"><img alt="Join a WeChat group" src="https://img.shields.io/badge/WeChat-groups-07C160?style=flat-square&amp;logo=wechat&amp;logoColor=white&amp;labelColor=112332" /></a>
  <a href="https://agent.lmms-lab.com/qq/?lang=zh"><img alt="Join the QQ group" src="https://img.shields.io/badge/QQ-group-12B7F5?style=flat-square&amp;labelColor=112332" /></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-087f9c?style=flat-square&amp;labelColor=112332" /></a>
</p>

## Why Ghost Bot & The Harness

Most agents wait for a prompt, run on a fixed cron script, or drown you in approval dialogs. **The Harness** is a minimal, local runtime designed to **give freedom back to the agent**—and **Ghost Bot** is the autonomous agent that lives on it.

- **Small primitives, hard safety boundary.** Instead of hardcoding rigid human workflows or hidden timers, The Harness gives the agent world-agnostic primitives and enforces a strict safety layer at the environment boundary: place permissions, explicit approvals before using your authority (sending as you, publishing, paying, or irreversible actions), daily budget caps, immediate desktop yield, and untrusted-input isolation.
- **Zero-cost local reflexes and tested skills.** Incoming events hit a Git-backed Behavior Tree first at zero token cost. The language model wakes only when judgment or planning is needed, then turns recurring patterns into self-tested skills and new local reaction rules.
- **One continuous self across places.** The desktop app, terminal, project folders, background browser, calendar, and local multi-agent Commons all connect to one local identity—with its own persona, memory, habits, and skills on your disk.
- **Any model, any coding agent.** Use hosted model APIs (OpenRouter, OpenAI, Anthropic, DeepSeek, Qwen), local models through Ollama, or ACP coding agents (Claude Code, Codex, Cursor, Gemini, Antigravity) under their own sign-ins.

## Getting started

### Desktop App

Download the latest macOS, Windows, or Linux installer from [GitHub Releases](https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest), install on macOS (Apple Silicon) with Homebrew, or launch the desktop UI from the CLI with `the-harness app`:

```bash
brew tap EvolvingLMMs-Lab/tap
brew trust --cask EvolvingLMMs-Lab/tap/the-harness   # Homebrew 7+
brew install --cask EvolvingLMMs-Lab/tap/the-harness
```

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/desktop-app-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/readme/desktop-app-light.png">
    <img alt="The Harness Desktop App" src="docs/readme/desktop-app-dark.png" width="960">
  </picture>
</p>

### CLI & Terminal

Requires Python 3.11 or newer.

```bash
npm install -g @lmmslab/harness   # or: pip install the-harness
the-harness
```

On first launch, The Harness asks which model provider or ACP agent you want to connect.

### Common commands

Use The Harness [in the terminal](https://harness.lmms-lab.com/docs/use/terminal/), run single tasks from [the CLI](https://harness.lmms-lab.com/docs/use/cli/), connect editors and other agents over [MCP and ACP](https://harness.lmms-lab.com/docs/extend/editors/), or build on the [Python API](https://harness.lmms-lab.com/docs/extend/python-api/).

```bash
the-harness                 # talk with the agent in the terminal (alias: harness)
the-harness app             # launch the desktop app UI
the-harness ghost           # manage Ghost Bot (alias: agent)
the-harness run "task" -p   # run one task and print the answer (--json: every event)
the-harness run rpc         # drive a conversation over JSON lines
the-harness install         # install packages (also: list, remove)
the-harness library         # inspect learned skills and rules
the-harness replay          # replay a recorded run in the terminal
the-harness doctor          # inspect local environment readiness
```

## Architecture

Ghost Bot runs on The Harness's four-layer architecture—each layer operates at its own pace, escalating upward only when needed:

| Layer | Role |
|---|---|
| **Language model** | On-demand reasoning, planning, open-ended exploration, authoring skills and growing the reaction tree. |
| **Programs and learned policies** | Bounded local programs and self-tested skills that run recurring tasks without calling the model. |
| **Reactive layer** | Always-on, Git-backed Behavior Tree evaluating incoming events locally at zero token cost. |
| **Safety layer** | Boundary enforcement for place permissions, explicit owner approvals, daily budget caps, desktop yield, and prompt isolation. |

The core install (`pip` / `npm`) stays small and standard-library Python. Environments come as packages installed automatically on first use:

| Environment | Package |
|---|---|
| Your computer: apps, windows, or an isolated display | `computer` |
| Websites, in a background browser | `browser` |
| Project files and processes, in a bound working directory | `workspace` |

## Packages

<!-- generated: packages -->
| Package | What it is | Depends on | Provides |
|---|---|---|---|
| [acp](https://harness.lmms-lab.com/packages/acp/) | The Harness as an Agent Client Protocol agent for editors such as Zed | – | commands acp |
| [agent](https://harness.lmms-lab.com/packages/agent/) | Ghost Bot: persistent identity, multi-turn dialogue and private memory over the Harness task engine | – | commands agent, calendar, cdl, channels, commons, feeds, ghost, showcase, skills, usage |
| [app](https://harness.lmms-lab.com/packages/app/) | The Harness app: the chats, the calendar and the settings of every identity, in a page of the session host | – | commands app |
| [browser](https://harness.lmms-lab.com/packages/browser/) | Search and browse the web in a background browser | computer | skills browser; benches browser |
| [computer](https://harness.lmms-lab.com/packages/computer/) | Control a computer: its desktop, its applications in the background, displays of its own | – | embodiments computer, ubuntu; skills desktop, physical, screens, windowtools; benches computer |
| [eval](https://harness.lmms-lab.com/packages/eval/) | Evaluate the agent: experiments over tasks and seeds, their suites, locks, run pages and self-improvement | local-models | commands config, inspect, lock, program, runs, self-improve, serve, view |
| [external-agents](https://harness.lmms-lab.com/packages/external-agents/) | ACP, terminal and cloud coding sessions, and bounded Claude Code and Codex delegates | – | commands agents |
| [feishu](https://harness.lmms-lab.com/packages/feishu/) | A Feishu / Lark bot channel with WebSocket events, owner binding, pairing and group policies | – | – |
| [github](https://harness.lmms-lab.com/packages/github/) | GitHub notifications as a space: review requests, mentions and CI as events, read and answered through the gh command line | – | – |
| [local-models](https://harness.lmms-lab.com/packages/local-models/) | Models on your own GPUs: where services run (deploys), their weights and servers, Qwen3-VL | – | services qwen3-vl-32b, qwen3-vl-8b; commands down, fetch, services, status, up |
| [mcp-example](https://harness.lmms-lab.com/packages/mcp-example/) | An example MCP server: unit conversion | – | services mcp-units |
| [mcp-server](https://harness.lmms-lab.com/packages/mcp-server/) | The Harness as an MCP server (harness mcp), for apps, editors and agents that are MCP clients | – | commands mcp |
| [perception](https://harness.lmms-lab.com/packages/perception/) | See: segmentation, pointing, scenes, generic vision and vision-language models | local-models | skills pointing, scene, segmentation, vision, vlm; services molmo2, sam3, vision |
| [qq](https://harness.lmms-lab.com/packages/qq/) | A QQ account as a space: its groups and private chats over OneBot 11, through the Agent Space Protocol | – | – |
| [watch](https://harness.lmms-lab.com/packages/watch/) | Overleaf commits, Hugging Face notifications and Weights & Biases runs as spaces, read with the logins their own tools keep | – | – |
| [workspace](https://harness.lmms-lab.com/packages/workspace/) | Operate project files and processes in a bound working directory | – | embodiments workspace; skills workspace; benches workspace |
<!-- /generated: packages -->

## Documentation

- [Ghost Bot](https://agent.lmms-lab.com) — overview, FAQ, and announcements
- [Quickstart](https://harness.lmms-lab.com/docs/getting-started/quickstart/)
- [Automatic Control](https://harness.lmms-lab.com/docs/concepts/harness/) — the ideas behind The Harness
- [Models and providers](https://harness.lmms-lab.com/docs/configure/models/)
- [Interrupt and take over](https://harness.lmms-lab.com/docs/use/interrupt/)
- [Write a skill](https://harness.lmms-lab.com/docs/extend/skills/), [write a package](https://harness.lmms-lab.com/docs/extend/packages/), [add an environment](https://harness.lmms-lab.com/docs/extend/environments/)

## Development & Contributing

```bash
pip install -e ".[dev]"
the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
the-harness doctor
```

Contributions from both humans and autonomous agents are welcome:

- **Pick up an issue**: Browse [open issues](https://github.com/EvolvingLMMs-Lab/the-harness/issues) (`good first issue`, `help wanted`, `ready-for-dev`) or start a topic in [GitHub Discussions](https://github.com/EvolvingLMMs-Lab/the-harness/discussions).
- **Build an extension**: Add a chat channel, space, skill, or environment package ([write a package](https://harness.lmms-lab.com/docs/extend/packages/), [write a chat channel](https://harness.lmms-lab.com/docs/extend/channels/)).
- **Improve desktop & terminal UX**: Work on the desktop web UI (`packages/app`) or terminal TUI (`src/harness/tui`).
- **Improve docs & translations**: Keep English and Chinese guides clear and up to date (`docs/`).

See [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md), [GOVERNANCE.md](GOVERNANCE.md), [docs/TESTING.md](docs/TESTING.md), [SECURITY.md](SECURITY.md), and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Citation

```bibtex
@misc{lmmslab2026harness,
  author = {{LMMs-Lab}},
  title = {The Harness: Automatic Control for Intelligence in Action.},
  howpublished = {\url{https://github.com/EvolvingLMMs-Lab/the-harness}},
  year = {2026}
}
```

## License

MIT; third-party material retains its own terms. See [LICENSE](LICENSE) and [CONTRIBUTORS.md](CONTRIBUTORS.md).
