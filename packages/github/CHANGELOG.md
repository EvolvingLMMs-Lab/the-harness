# Changelog

## 0.6.0

- Each account you connect to an identity, and each MCP server, is an object of the App in the agent's world: `/App/slack` contains the conversations there, and what can be done there are its programs. The agent can install what comes with the app by itself, or asks you to; you give the token, which never enters its world. Who comes in is decided there. A person or a group that writes first waits until you admit them, in Settings › Channels or with `/channels` in the terminal chat; pairing codes and owner codes are gone, and whoever was let in before still is. What the agent may do there without asking is yours to change too. An account can be disconnected, with everything in it kept, or removed. Pictures and files go both ways on Telegram, Discord, Slack, Feishu, QQ, Matrix and by email. The setting for what wakes the agent is gone: every message and notification reaches its world, and the agent decides. `the-harness channels groups`, `pair` and `owner-code` are gone: `who` shows who comes in, and no command decides it, because an agent can execute commands too.
- A comment on a GitHub issue or pull request is a message in the repository's group chat of the agent, from whoever wrote it. Any other notification of GitHub, Hugging Face, Overleaf or Weights & Biases is a new item of the agent's subscription to the page it is about, and does not reach the agent without one.

## 0.5.0

- Fix Antigravity ACP PascalCase `harness-host` MCP bridge tool recognition (`ServerName` / `ToolName` / `Arguments`, `"MCP Tool ..."` titles, and `call_mcp_tool` wrappers) so channel and shared-room turns can call whitelisted host tools such as `life__act` (`github.read`/`github.reply`) while keeping fail-closed anti-spoofing; persist `GitHubSpace` deduplication and reply watermarks across restarts and distinguish self-only updates from external comments/reviews on self-authored watched PRs.
- `github.notification` events for pull requests in watched repositories now carry `files`, the changed paths (the first 100, with `files_truncated` when there are more), so Behavior Tree conditions and the `affinity_reservoir` skill can relate pull requests that touch the same code. Each pull request update it reports costs one `pulls/<n>/files` call, at most 10 a poll; past that, or when the call fails, the event arrives without `files`.

## 0.4.0

- Add watched-repository reply policies (`local`, `approve`, `auto`), optional dedicated bot token support (`HARNESS_GITHUB_TOKEN`), `author_type` bot metadata, PR review/inline-comment reading, and remote read-only repository inspection (`github.tree`, `github.file`, `github.search`) to the `github` channel, along with channel-agnostic L4 reply approval (`reply_approval` in `evaluate_policy`) and out-of-the-box read-only Behavior Tree skill execution on unmuted channels.
- Watched-repository `github.notification` events now include a bounded `body` preview and enrich matching `/notifications` updates in the same poll with `author`, `state`, `draft`, `labels`, and `body` without extra GitHub API calls.

## 0.3.0

- `github` can now watch specific repositories (`repos` channel field or `--repos owner/repo,...`) directly for new and updated issues and pull requests without GitHub Watch, adds `pulls_and_issues`, `pulls` and `issues` wake policies, and includes pull request file diffs and recent issue/PR comments in `github.read`.

## 0.2.0

- New `github` package: your GitHub notifications, through the `gh` command line you are signed in with, are a channel of an agent identity. A review request, a mention, an assignment, a failed CI run or a security alert wakes the agent (`wake = involved`, or `all`, `off`); it can read the thread with its latest comment, mark it read, or comment after approval.
- Background subprocesses on Windows now consistently pass `CREATE_NO_WINDOW` through a shared helper so the desktop app no longer flashes black console windows.
