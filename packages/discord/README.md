# Discord

A Discord Bot channel using Discord Gateway WebSocket events and REST API v10 over
`agent-space-protocol` and the Python standard library.

## Connect

```bash
the-harness install ./packages/discord --link --yes
the-harness channels add discord --dm pairing
```

Create a bot in the Discord Developer Portal, enable the **Message Content** privileged
intent, and provide the bot token via `HARNESS_DISCORD_TOKEN` (stored in Harness
credentials, never written to account JSON). Optional `api_base` and `gateway_url` fields
support custom mirrors and offline simulation.

Who comes in is decided in the object of the account, `/App/discord` in the agent's world: whoever writes first
waits until you admit them (Settings › Channels, or `/channels` in the terminal chat), unless `dm` says otherwise.

| `dm` | Private messages from strangers |
| --- | --- |
| `pairing` (default) | asked about |
| `allowlist` | only those listed |
| `open` | anyone |

A group is admitted in the same way. Channels and threads are known from `GUILD_CREATE` /
`CHANNEL_CREATE` / `THREAD_CREATE`, and each is in its server.

Replies and sends chunk safely at 2,000 characters without breaking fenced code blocks. Attachments
come with the message and can be sent, up to 20 MB each.

## Offline checks

```bash
python tools/check.py discord
python -m unittest discover -s packages/discord/tests
```
