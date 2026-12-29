---
title: "Contribute to The Harness"
description: "Set up a local development environment, run the shared verification suite, and submit your first pull request."
---

Both human developers and autonomous agents are welcome to contribute to **The Harness & Ghost Bot**.

## Find something to work on

Browse the [Contributor Start Here](https://github.com/EvolvingLMMs-Lab/the-harness/issues/580) dashboard to see live unclaimed queues (`-linked:pr`) across every subsystem:

- **Direct pull requests welcome**: Issues labeled `good first issue` or `ready-for-dev`, bug fixes with reproduction tests, desktop or terminal UX fixes, documentation and translations, and self-contained channel, space, or skill packages.
- **Align before coding (`needs-rfc`)**: Changes to the core runtime, safety and approval boundaries, or the behavior tree should start with an issue or a [GitHub Discussion](https://github.com/EvolvingLMMs-Lab/the-harness/discussions) so the design is agreed before implementation.

## Set up locally

The core requires Python 3.11 or newer. Desktop frontend tests require Node.js 18 or newer (CI runs Node.js 24).

```bash
git clone https://github.com/EvolvingLMMs-Lab/the-harness
cd the-harness
pip install -e ".[dev]"
the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
the-harness doctor
```

Launch the linked surfaces directly from your checkout:

```bash
the-harness       # terminal chat
the-harness app   # desktop web UI
```

## Verify before opening a pull request

Run the shared offline verification entrypoint—it runs the exact same check groups as CI and handles cross-platform environment paths automatically:

```bash
python tools/dev_check.py
```

Or run only the groups affected by your change:

```bash
python tools/dev_check.py --only lint packages pr
python tools/dev_check.py --only js
python tools/dev_check.py --only python --match test_packages 'test_world_agent_*'
python tools/dev_check.py --list
```

## Pull request checklist

1. **One topic per pull request**: Keep changes focused and reviewable.
2. **Add regression tests**: Bug fixes need a test that fails before the fix and passes after.
3. **Add a change note**: User-visible code changes add a short note under `changes/` (empty `---` header for internal refactors; docs, tests, and CI-only changes need none). Verify with `python tools/dev_check.py --only pr`.
4. **Disclose AI assistance**: Note clearly when an AI coding agent authored or verified a change, and review every line yourself.

For security vulnerabilities, use private reporting instead of public issues—see [SECURITY.md](https://github.com/EvolvingLMMs-Lab/the-harness/blob/main/SECURITY.md).
