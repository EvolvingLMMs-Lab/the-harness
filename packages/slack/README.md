# Slack

Connect one Slack app to one Ghost Bot identity over [Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/). The channel uses the Agent Space Protocol SDK bundled with The Harness and Python's standard library. It needs outbound HTTPS and WebSocket access.

## Set up Slack

1. Create a [Slack app](https://api.slack.com/apps) in your workspace. Enable Socket Mode and create an app-level token with `connections:write`.
2. Add bot scopes `app_mentions:read`, `chat:write` and `reactions:write`. Subscribe to the `app_mention` bot event.
3. Enable only the conversation types you need. The message subscriptions deliver replies that don't mention the bot again.

   | Conversations | Bot scopes | Bot events |
   | --- | --- | --- |
   | Direct messages | `im:history` | `message.im` |
   | Public channels | `channels:history` | `message.channels` |
   | Private channels | `groups:history` | `message.groups` |

4. For DMs, enable sending messages on the app's **App Home → Messages** tab. Install or reinstall the app and invite the bot into selected channels.

## Connect the account

Supply `SLACK_APP_TOKEN` (app-level token) and `SLACK_BOT_TOKEN` (bot OAuth token) in the host process environment before starting The Harness. Keep them out of files and command arguments. Use one running channel per app because Slack can distribute events across connections.

```sh
the-harness install ./packages/slack --link --yes
the-harness channels add slack --allow C123ABC,U456DEF
```

`--allow` is optional: channel IDs (`C` or `G`) and member IDs (`U` or `W`) that come in from the beginning. Whoever else writes first waits until you admit them (Settings › Channels, or `/channels` in the terminal chat). Of a channel only mentions and replies to recent threads the bot started or was mentioned in are heard, until you have it hear everything. Files come with the message and can be sent (`files:read`, `files:write`), and `im:write` lets the agent write to somebody first. When a message that was delivered is edited or deleted, the agent has it as changed, as long as it is among the last 256. The bot ignores other traffic, including bot messages and group DMs.

Only the owning ASP identity can enter. Who comes in, and what the agent may do, is decided in the object of the account, `/App/slack` in its world.

| Verb | Target | Arguments |
| --- | --- | --- |
| `slack.send` | `group:C123ABC` or `dm:U456DEF` | `text`, `blocks` |
| `slack.reply` | Received message ID | `text`. Replies stay in the original thread or DM |
| `slack.react` | Received message ID | `emoji`, e.g. `eyes` |
| `slack.read_history` | Chat ID | Optional `limit` from 1 to 15. Returns conversation history, excluding thread expansion |

Keep the local account record private. It contains incoming text and action receipts. The channel keeps a rolling window of 256 messages for replies and duplicate detection. It reconnects automatically without backfilling missed events. Check Slack before retrying a delivery with an unknown outcome.

## Test offline

```sh
python -m unittest discover -s packages/slack/tests -v
python tools/check.py slack
```
