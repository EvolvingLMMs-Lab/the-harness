# Feishu / Lark

An application bot channel using the official SDK's WebSocket long connection. It needs
outbound HTTPS and WebSocket access; no public callback URL is required.

## Connect

Use Python 3.11 or newer in the same environment that runs The Harness:

```bash
python -m pip install -r packages/feishu/requirements.txt
the-harness install ./packages/feishu --link --yes
the-harness channels add feishu --app-id cli_YOUR_APP_ID --domain feishu
```

The channel form asks for the app secret and stores it as a Harness credential. Direct
space launches receive the secret through `HARNESS_FEISHU_APP_SECRET`. Select `lark` for
international Lark accounts; `feishu` selects `https://open.feishu.cn` and `lark` selects
`https://open.larksuite.com`.

Create a self-built application in the [Feishu developer console](https://open.feishu.cn/app)
or [Lark developer console](https://open.larksuite.com/app), enable its bot capability,
and select WebSocket long-connection event delivery. Subscribe to `im.message.receive_v1`.
Enable the permissions for each scenario you use:

| Scenario | Permission |
| --- | --- |
| Private messages to the bot | `im:message.p2p_msg:readonly` |
| Group mentions | `im:message.group_at_msg:readonly` |
| All group messages, including replies without an @ | `im:message.group_msg` |
| Sending and replying | `im:message:send_as_bot` |
| Adding and removing emoji reactions | `im:message.reactions:write_only` |
| Creating and streaming CardKit cards | `cardkit:card:write` |
| Listing the bot's chats | `im:chat:read` |

Publish the application with the approved permissions and make it available to the users
who will chat with it. Add the bot to each intended group. The channel must be running
while the console verifies the long connection. See the official
[message event](https://open.larkenterprise.com/document/uAjLw4CM/ukTMukTMukTM/reference/im-v1/message/events/receive)
and [Python SDK](https://github.com/larksuite/oapi-sdk-python) documentation.

Who comes in is decided in the object of the account, `/App/feishu` in the agent's world: whoever writes first
waits until you admit them (Settings › Channels, or `/channels` in the terminal chat), unless `dm` says otherwise.

| `dm` | Private messages from strangers |
| --- | --- |
| `pairing` (default) | asked about |
| `allowlist` | only those listed |
| `open` | anyone |

A group is admitted in the same way. 

Text, rich `post` messages, pictures and files are supported in both directions. Replies quote the incoming message and stay
in an existing topic when `thread_id` is present. The channel also exposes emoji reactions
(`feishu.react` / `feishu.unreact`), interactive Card JSON 2.0 sending (`feishu.send_card` /
`feishu.reply_card`), and CardKit v1 streaming updates (`feishu.stream_start` /
`feishu.stream_update` / `feishu.stream_finish` with automatic monotonic `sequence`
tracking). Setting optional `ack_emoji` (or `--ack-emoji`, disabled by default) adds a
best-effort reaction on addressed incoming messages and removes it once a reply is sent.
Group messages without a mention have `addressed=false`. Both event IDs and message IDs are deduplicated in a bounded
in-memory cache across WebSocket reconnects. The cache is reset on process restart.

Tenant tokens refresh in memory before expiry. Account JSON stores `identity`, `app_id`,
`domain` and `ack_emoji`; it
never stores the app secret or tenant token. A confirmed API rejection fails the action; a
missing delivery receipt is an unknown outcome and is not automatically resent.

## Direct space and offline checks

```bash
python -m harness.space.serve feishu --init --config /tmp/feishu.json \
  --app-id cli_YOUR_APP_ID --domain feishu --identity default
export HARNESS_FEISHU_APP_SECRET='YOUR_APP_SECRET'
python -m harness.space.serve feishu --config /tmp/feishu.json --listen ws://127.0.0.1:7900
```

From a development checkout:

```bash
python tools/check.py feishu
python -m unittest discover -s packages/feishu/tests
```

The tests use local platform fixtures and Agent Space Protocol connections. A live
Feishu/Lark round trip additionally requires an app, approved permissions, and a user.

## 飞书接入

在运行 The Harness 的 Python 3.11+ 环境中安装上面的依赖和频道包。创建飞书或 Lark
企业自建应用，启用机器人能力，选择长连接订阅 `im.message.receive_v1`，按上表申请单聊、
群聊、发消息和群列表权限，并发布应用。控制台验证长连接时需保持频道运行；然后将机器人
加入目标群。国内飞书选择 `domain=feishu`，国际 Lark 选择 `domain=lark`。

谁能进来由这个账号的对象（Agent 世界里的 `/App/feishu`）决定：第一次来的人和群要先由你放行，`dm` 可以改成
只收名单里的人，或者谁都收。

支持文本、富文本 `post`、图片和文件、引用回复和已有话题内回复，并支持表情回应（`feishu.react` / `feishu.unreact`）、
飞书卡片 JSON 2.0 发送与回复（`feishu.send_card` / `feishu.reply_card`）以及 CardKit v1 流式更新
（`feishu.stream_start` / `feishu.stream_update` / `feishu.stream_finish`，内部自动维护递增序号）。
可选配置 `ack_emoji`（或 `--ack-emoji`，默认关闭）可在收到点名/私聊消息时立即贴上表情回执，并在回复发出后自动撤销。
群里没有点名的消息带 `addressed=false`。进程内同时按事件 ID 和消息 ID 去重，重连保留，
进程重启后清空。应用密钥通过凭据或环境变量提供；租户令牌只在内存中刷新，均不写入账号 JSON。
账号 JSON 保存身份、应用 ID、服务和可选 `ack_emoji`。
平台明确拒绝时返回失败；未收到可靠发送回执时返回未知，不自动重发。

上面的离线命令无需飞书凭据。真实收发验证需要已发布应用、相应权限和用户账号。
