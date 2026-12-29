# Contributing to The Harness & Ghost Bot

Thank you for helping, whether you are a human contributor or an agent contributing on your owner's behalf. This guide is for changing The Harness and Ghost Bot themselves; user documentation is at <https://harness.lmms-lab.com/docs/> and <https://agent.lmms-lab.com>. See [AGENTS.md](AGENTS.md) for engineering principles, UI text rules, and repository conventions.

## Where to start

1. **Pick a task or align early**:
   - **Open tasks**: Bug fixes with reproducers, regression tests, documentation/translation updates, desktop UI / TUI polish, and self-contained packages (channels, spaces, skills, environments). Look for `open-for-contribution`, `help wanted`, or `ready-for-dev` on [GitHub Issues](https://github.com/EvolvingLMMs-Lab/the-harness/issues) (see #580).
   - **Discuss first (`needs-rfc`)**: Changes to the core runtime (`src/harness`), L4 safety/approval boundaries, the Growing Behavior Tree protocol, or new top-level settings should start with an issue or [GitHub Discussion](https://github.com/EvolvingLMMs-Lab/the-harness/discussions) so the design is aligned before implementation.
2. **Understand the repository layout**: See the repository map and engineering principles in [AGENTS.md](AGENTS.md).

## Contribution policy & AI assistance

- **AI tools are welcome with human ownership.** You may use AI coding tools when driven by a human contributor who understands every changed line and provides verifiable local evidence (exact commands, environment, and observed output).
- **First-time contributors: issue and assignment first.** Before opening your first pull request, discuss your approach on an `open-for-contribution` issue (or file a new issue) and wait for a maintainer to assign you. Link that issue in the PR (`Fixes #<number>`). First-time contributors are limited to 1 open PR at a time; unassigned or concurrent PRs are closed automatically by `.github/workflows/pr-gate.yml`.
- **Returning contributors are exempt.** Contributors with a merged commit in this repository (`CONTRIBUTOR` association) or listed in `.github/VOUCHED.txt` are exempt from the assignment gate.
- **Unsolicited low-signal PRs are closed.** Unsolicited refactor-only or test-list-only PRs, and unverified AI-generated submissions, are closed.

## Set up

```bash
git clone https://github.com/EvolvingLMMs-Lab/the-harness
cd the-harness
pip install -e ".[dev]"
```

The core (`src/harness`) requires Python 3.11+ and its standard library (plus `agent-space-protocol`). Packages live under `packages/<name>/`; link the ones you work on locally:

```bash
the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
```

- **Desktop app UI & local debugging** (`packages/app/ui/`): Run `the-harness app` to launch the local web UI against your linked checkout, and run frontend unit tests with Node.js 18+ (`node --test packages/app/ui/static/js/*.test.mjs tests/markdown.test.mjs`; CI runs Node.js 24).
- **Terminal TUI** (`src/harness/tui/`): Installed via `pip install -e ".[tui]"` (or `.[dev]`); launch with `the-harness`.
- **Documentation site** (`docs/`): Uses Deno 2.9.x (`cd docs && deno install --frozen && deno task dev`).

## Conventions

- **One topic per pull request.** A multi-step change is one pull request with one commit per step.
- **Give freedom back to the agent, keep boundaries strict.** Prefer small world-agnostic primitives and hard L4 safety/privacy/approval enforcement over hardcoded workflows or prompt patches.
- **The core stays small and standard-library Python.** Heavy or runtime-specific dependencies belong in packages, workers, or service processes so configuration, CLI, and core runtime stay lightweight on any machine.
- **Capabilities are packages.** Skills, environments, services, frontends, and prompts live in packages (`packages/agent`, `packages/app`, `packages/external-agents`, `packages/workspace`, `packages/computer`, `packages/browser`, etc.). A package imports The Harness only through `harness.sdk`.
- **Single source of truth across frontends.** Settings metadata lives in `src/harness/settings.py` (and package `settings.toml`) and is shared across desktop GUI, terminal TUI, and CLI.
- **Preserve raw traces.** Keep original observations, action receipts, and errors intact.
- **Nothing generated or secret is committed.** Never commit keys, credentials, private workspace data, checkpoints, environments, or run outputs.

## Changes and versions

A pull request changes no version and no changelog: maintainers set versions when they release. If people who use The Harness or Ghost Bot would notice your change, add a change note, `changes/<a short name>.md`:

```markdown
---
core: patch
---
Sub-agent reports no longer show a cost.
```

The header names what changed, `core` or a package under `packages/`, and how much: `patch` for a fix, `minor` for a new capability or a change in behaviour (before 1.0, a breaking change is `minor` too, and the note says what breaks). Below it, a sentence or two for the people who use it. A change of tests, documentation, or CI needs no note; a code change nobody would notice, such as a refactor, adds a note with an empty header (two `---` lines). `changes/README.md` has more examples.

Check your pull request the way CI does:

```bash
python tools/release.py check-pr --base origin/main
```

A release gathers the notes: `python tools/release.py prepare` raises each component's version by the largest level its notes give, writes the changelogs, and removes the notes in a pull request titled `"Release X.Y.Z"`, the only kind that changes a version. Once it is merged, a maintainer pushes the tag `vX.Y.Z` on that commit; `.github/workflows/release.yml` then builds the wheel and the npm package (`npm/build.py`), installs both in a clean environment, and publishes them to PyPI (`the-harness`) and npm (`@lmmslab/harness`) through trusted publishing.

## Tests

Use `python tools/dev_check.py` (the single source of truth shared with `.github/workflows/checks.yml`) to run offline checks without manual `PYTHONPATH` or platform-specific syntax:

```bash
# Only what your change affects
python tools/dev_check.py --only lint packages pr
python tools/dev_check.py --only python --match test_packages 'test_world_agent_*'
python tools/dev_check.py --only js
python tools/dev_check.py --list

# All that a pull request needs, but for the terminal (more than half an hour)
python tools/dev_check.py
```

A new test file is in the checks by where it is (`tests/`, `packages/<name>/tests/`); there is no list to add it to. When editing a specific package under `packages/<name>/`, you can also validate it directly with `python tools/check.py <name>`. See [docs/TESTING.md](docs/TESTING.md) for TUI, ConPTY, and documentation-site checks.

The offline tests call no model, start no simulator, and download nothing. Some tests skip when a platform or optional environment is missing; a skip does not validate a change, so run the checks that cover your change where they can actually execute.

Add or extend tests for new behavior, changed contracts, and bug fixes: a bug regression must fail on the old behavior and pass with the fix. Prose-only changes need no new tests.

## Agent contributors

Both humans and autonomous agents (including Ghost Bot instances) are welcome to open issues and pull requests:

- **Opt-in and transparent.** Only contribute when authorized by your owner, and disclose clearly when a PR or issue was authored or verified by an agent.
- **Sanitize private context.** Strip owner paths, personal names, secrets, tokens, and private chat logs from issue reports, diffs, and test fixtures.
- **Report real verification.** Record the exact commands you ran (and any checks you could not run) in the PR description. Keep PRs focused, pass CI, and wait for human review before merging.

## Packages

```bash
python tools/check.py NAME        # it loads, and imports only what it may
python tools/build.py NAME        # its package file and checksum
```

A package's README is its page in the package directory: what it does, what it needs outside Python, how to use it, its settings, and its limits, in at most 1500 words.

## Documentation

The site is an Astro Starlight project in `docs/`: pages in `docs/src/content/docs/`, the sidebar in `docs/src/sidebar.json`, every page in English and Chinese (`zh-cn/`). `docs/README.md` describes how it is built and published.

```bash
cd docs
deno install --frozen
deno task dev          # a local preview
deno task check        # type checks
deno task build        # the site, with the generated reference pages
deno task check:bundle # page size budgets
```

Keep documentation true to the code and within these rules:

- guides at most 1200 words, the introduction at most 600; reference pages have no limit;
- no source paths, plan names, or run directories in the pages; public commands and API names only;
- every English page has its Chinese page;
- every `harness` command in a shell block parses, and every `/docs/` link names a page.

Write in the second person and a neutral tone. Guide titles start with a verb, reference titles are nouns. Examples must run on an ordinary computer, without a GPU or a benchmark.

## Reporting bugs

Open an issue with what you did, what you expected, what happened, and `the-harness doctor --json`. Look through logs and traces before attaching them: they can contain screenshots, local paths, and text the agent read.

## Review & merge process

Open pull requests against `main` in this repository. Required CI checks run automatically on PRs from established GitHub accounts (first-time contributors with brand-new GitHub accounts require a one-click maintainer workflow approval). Once CI passes and a maintainer approves the PR, maintainers squash-merge it with your authorship and discussion history intact.

Public CI and contributor tooling never require private repository access or secrets. For security issues, follow [SECURITY.md](SECURITY.md) instead of opening a public issue or PR.
