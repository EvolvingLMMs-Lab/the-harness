---
title: "写一个聊天渠道"
description: "把一个聊天服务声明成渠道：它的字段、登录方式、群、主人，以及 agent 使用的动词。"
---

**渠道**是一个 agent 身份能被找到的聊天服务：在那里给它写消息的每个人和它各有一个对话，它被放进的每个群是它的世界里的一个群聊。The Harness 不认识任何一种具体的聊天服务。渠道来自扩展包；接入一个账号时，app、终端聊天和命令行要问什么、显示什么，全部来自这个包的声明。

一个渠道包都没有安装时，渠道类型的列表是空的，每个前端都会说明渠道从哪里来：`the-harness list --available` 列出 registry 里的包，`the-harness install NAME` 安装一个。如需从最小可运行模板起步，可直接复制仓库中的 [`examples/minimal-channel`](https://github.com/EvolvingLMMs-Lab/the-harness/tree/main/examples/minimal-channel)。

## 渠道是什么

渠道是包提供的一个[空间](/docs/zh-cn/concepts/spaces/)，它的声明里多一张表：

```toml
# spaces/chat.toml in the package
line = "An account of Example Chat"
entry = "example_chat.space:main"      # runs the space for one account

[channel]
name = { en = "Example Chat", zh = "示例聊天" }
about = { en = "One account of the Example Chat service", zh = "示例聊天服务的一个账号" }
serve = ["--config", "{config}", "--server", "{server}"]
```

文件名就是渠道类型（这里是 `chat`）。`serve` 是为一个账号调用 entry 时的参数：`{config}` 是这个账号自己的文件，`{account}` 是账号名，`{identity}` 是它归属的身份，`{<id>}` 是某个字段的值。entry 还会收到 `--owner IDENTITY`（谁可以在这个空间里取得主人角色），并在开始监听后打印 `{"space": "ws://..."}`，和所有由包提供的空间一样。

文字用中英两种语言给出（`{ en = "...", zh = "..." }`）；只写一个字符串时两种语言都用它。

## 四步

接入一个账号总是按这个顺序进行。归属身份由前端先选好，其余的都来自声明。

### 1. 身份和策略：`fields`

```toml
[[channel.fields]]
id = "dm"
kind = "choice"                        # choice, text, bool or secret
label = { en = "Private messages from strangers", zh = "陌生人私聊" }
help = { en = "You and paired people can always talk to it", zh = "你和已配对的人始终可以和它私聊" }
default = "pairing"
choices = [
    { value = "pairing", en = "Give a pairing code", zh = "给一个配对码" },
    { value = "open", en = "Anyone", zh = "任何人" },
]

[[channel.fields]]
id = "server"
label = "Server address"
default = "wss://chat.example"

[[channel.fields]]
id = "token"
kind = "secret"
env = "EXAMPLE_CHAT_TOKEN"             # how the entry receives it
required = true
label = { en = "Bot token", zh = "机器人 token" }
```

前端为每个字段画一个控件。字段的值写进账号的文件（身份文件夹里的 `channels/<account>.json`，和 `identity` 放在一起）。`secret` 不写进这个文件，而是和凭据存在一起，通过它指定的环境变量交给 entry。

### 2. 登录：`login`

```toml
[channel.login]
text = { en = "Scan the code with Example Chat on your phone.", zh = "用手机上的示例聊天扫码。" }
verb = "chat.login"       # optional: what the login shows now
online = "chat.online"    # the event that says it logged in or out (data.online)
```

账号等待登录时，前端显示 `text`（其中的 `{<id>}` 换成字段的值）。声明了 `verb` 时，会以主人的身份调用它，并把它的结果也显示出来：`qr`（一张图片，`data:` URL）、`url`（一个要打开的链接）、`text`（一行文字）。收到 `online` 事件，或者它的群列表能够返回时，这个账号就算登录了。

### 3. 群：`groups`

```toml
[channel.groups]
list = "chat.groups"          # -> {groups: [{group, name, entered}]}
enter = "chat.enter_group"    # args {group, mode}
leave = "chat.leave_group"    # args {group}
member = "chat.membership"    # optional: the event that the account is in a group now or no longer (data: chat, member)
modes = [
    { value = "mention", en = "When it is named", zh = "被点名时" },
    { value = "all", en = "Every message", zh = "每条消息" },
]
```

账号默认不进任何群；由主人勾选它可以进的群。没有群的渠道不写这张表，这一步也就不显示。

### 4. 主人：`owner`

```toml
[channel.owner]
code = "chat.owner_code"      # -> {code, expires}
bound = "chat.owner_bound"    # the event once the code arrived (data.user)
text = { en = "From your own account, send this code to it.", zh = "用你自己的账号把这个码发给它。" }
```

一次性码和 `text` 一起，在接入账号时显示。收到 `bound` 事件后，那个账号就是主人。

## 消息和配对

```toml
[channel.messages]
event = "chat.message"   # data: chat, text, message, name, owner, addressed, group_name
reply = "chat.reply"     # object: the message; args {text}
send = "chat.send"       # object: the chat; args {text}
private = "private:"     # optional: what `chat` begins with for a private chat, the user follows
changed = "chat.changed" # optional: a message became another (data: chat, message, change, ...)

[channel.notifications]  # optional: what the service tells besides messages
event = "chat.notification"
said = ["comment"]       # the kinds, in `what` of the data, that are what somebody said

[channel.pairing]
requested = "chat.pairing_requested"   # data: user, name, code, expires
approve = "chat.pair"                  # args {code} -> {user}
revoke = "chat.unpair"                 # args {user}
```

消息事件里，`chat` 是 `private:<user>`（或以 `private` 声明的前缀开头）时表示私聊，其余的都是群；`owner` 表示发送者是已绑定的主人；`addressed` 表示这条消息点名了这个账号，或者是发给它的；`message` 是 `reply` 的对象。配对请求和账号列在一起。

`changed` 事件说明某个 `chat` 里的一条 `message` 后来怎样了，写在 `change` 里：`edited` 带新的 `text`；`withdrawn` 表示撤回；`reaction` 带 `reaction`（文字），取消时加 `removed: true`。`from` 是做这件事的人，平台没说就不写。`send` 和 `reply` 的结果里也带上 `message`，别人对 Agent 发出的消息的反应才找得到那条消息。

通知的 `what` 在 `said` 里时，它是一条消息，数据和消息一样。其余的通知，如果 Agent 订阅了它的 `url` 或 `sources`（它所属的那些页面的 URL）之一，就成为那个订阅的新条目，标题是 `text`；没有这样的订阅就丢掉。

空间把它了解到的东西用下面这些名字写进账号的文件，账号列表就是从这里读的：`owner`、`paired`（列表）、`pending`（`{code: {user, name, expires}}`）、`groups`（`{group: mode}`）。

## 试一下

```bash
the-harness install ./example-chat          # the package's folder
the-harness channels kinds                  # the kind, its fields and its steps
the-harness channels add chat --dm pairing  # asks for the rest in a terminal
the-harness channels                        # the accounts and pairing requests
```

同样的步骤，页面用 `GET` 和 `POST /api/agent/channels`，Python 用 `Agent.channel_kinds()`、`channel_add()`、`channel_groups()`、`channel_owner_code()`（[Python API](/docs/zh-cn/extend/python-api/)）。
