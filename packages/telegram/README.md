# Telegram

A Telegram Bot channel using Bot API HTTPS long-polling (`getUpdates`) over the Python
standard library. It requires only outbound HTTPS access to `api.telegram.org` (or a custom
`api_base`) with zero public IP, webhook server, or tunneling setup.

## Connect

Link or install the package in the environment running The Harness:

```bash
the-harness install ./packages/telegram --link --yes
the-harness channels add telegram --dm pairing
```

Create a bot with `@BotFather` on Telegram to obtain a bot token. The channel form stores
the token in Harness credentials and injects it via `HARNESS_TELEGRAM_TOKEN`. Change
`api_base` (default `https://api.telegram.org`) only if using a custom Bot API mirror or local
test server.

Who comes in is decided in the object of the account, `/App/telegram` in the agent's world: whoever writes first
waits until you admit them (Settings › Channels, or `/channels` in the terminal chat), unless `dm` says otherwise.

| `dm` | Private messages from strangers |
| --- | --- |
| `pairing` (default) | asked about |
| `allowlist` | only those listed |
| `open` | anyone |

A group is admitted in the same way. Groups are known as updates (`message` or `my_chat_member`) arrive.
When the bot is added to a group or removed from it on Telegram, the agent knows that it is in the
group or no longer. A message that is edited is changed for the agent too. The Bot API does not say
that a message was deleted, so a deleted one stays as it was.

Pictures, voice, video and other files come with the message and can be sent, up to 20 MB each.

Account JSON keeps `identity`, `api_base`, `known_groups` and the persisted `getUpdates` `offset`. Bot tokens are
never written to the account JSON file and are redacted from transport errors. Confirmed API
rejections fail the verb; missing HTTP receipts during `sendMessage` return an `unknown`
outcome and are never blindly resent.

## Direct space and offline checks

```bash
python -m harness.space.serve telegram --init --config /tmp/telegram.json --identity default
export HARNESS_TELEGRAM_TOKEN='YOUR_BOT_TOKEN'
python -m harness.space.serve telegram --config /tmp/telegram.json --listen ws://127.0.0.1:7900
```

From a development checkout:

```bash
python tools/check.py telegram
python -m unittest discover -s packages/telegram/tests
```

The test suite runs completely offline against a local mock Telegram Bot API HTTP server.

## Telegram 接入

在运行 The Harness 的 Python 3.11+ 环境中安装该包后即可使用，仅需标准库与外网 HTTPS
（无需公网 IP、Webhook 或内网穿透）。在 Telegram 中通过 `@BotFather` 创建机器人并获取
Token，凭据会通过 `HARNESS_TELEGRAM_TOKEN` 环境变量传入，绝不写入账号配置文件。

谁能进来由这个账号的对象（Agent 世界里的 `/App/telegram`）决定：第一次来的人和群要先由你放行，`dm` 可以改成
只收名单里的人，或者谁都收。图片、语音、视频和文件都能收发，每个最大 20 MB。机器人在 Telegram 上被拉进群或被移出群时，Agent
会知道自己在或不在那个群里；消息被编辑后，Agent 那里的也随之改变。Bot API 不会告知消息被删除，
所以删除的消息在 Agent 那里不变。
