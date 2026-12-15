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

- **Owner binding**: send the displayed 10-minute code to the bot in a direct message.
- **DM policies**: `pairing` (default), `allowlist`, `open`, `off`.
- **Guild channels & threads**: discovered via `GUILD_CREATE` / `CHANNEL_CREATE` /
  `THREAD_CREATE`; none are entered by default. Modes: `mention` or `all`.
- **Long messages & attachments**: replies and sends chunk safely at 2,000 characters without
  breaking fenced code blocks, and inbound attachment metadata is forwarded.

## Offline checks

```bash
python tools/check.py discord
python -m unittest discover -s packages/discord/tests
```
