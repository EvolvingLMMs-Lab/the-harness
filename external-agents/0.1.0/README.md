# external-agents

The `external-agents` package lets an agent of The Harness hand a task to another
harness's agent: Claude Code or Codex, run headless on this computer.

## Install

```bash
harness install external-agents
```

It also needs the CLI of the agent you use, installed and signed in once:

- Claude Code: `npm install -g @anthropic-ai/claude-code`, then `claude`
- Codex: `npm install -g @openai/codex`, then `codex`

A task that delegates to one of them installs this package on first use (as
`packages.auto_install` says). A CLI that is missing is an error that says how to install it.

## Use

In a program, as with any sub-agent:

```python
a1 = delegate("write a script that renames the photos in ./photos by date", agent="claude-code")
wait_agents([a1])
```

`agent` is `"claude-code"` or `"codex"`; `budget` (`calls`, `cost`, `seconds`) and `model`
work as for the harness's own sub-agents. The sub-agent works in a directory of its own
(under its parent's run), and what it makes there is its result's `files`.

- Claude Code runs `claude -p TASK --output-format stream-json --verbose --permission-mode
  acceptEdits --max-turns N`; Codex runs `codex exec --json --skip-git-repo-check
  --full-auto TASK`.
- Their text, tool uses and answer go to the sub-agent's trace, so the timeline shows them
  as its lane.
- What they spend is charged to the agent that started them as it is spent (Claude Code
  reports dollars; Codex reports turns and tokens), and they stop at their budget.
- `HARNESS_CLAUDE_CODE_COMMAND` or `HARNESS_CODEX_COMMAND` (a command line) runs another
  copy of the CLI than the one on PATH.
