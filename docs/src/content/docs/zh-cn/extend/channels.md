---
title: "写一个聊天渠道"
description: "把一个聊天服务声明成渠道：它的字段、登录方式、谁能进来，以及那里有什么、能做什么。"
---

**渠道**是一个 agent 身份能被找到的聊天服务：每个接入的账号是它的世界里 App 的一个对象 `/App/<账号>`：里面是那里的对话，那里能做的事是它的程序，谁能进来由它决定。The Harness 不认识任何一种具体的聊天服务。渠道来自扩展包；接入一个账号时，app、终端聊天和命令行要问什么、显示什么，全部来自这个包的声明。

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

## 接入一个账号

归属身份由前端先选好，其余的都来自声明。

### 字段：`fields`

```toml
[[channel.fields]]
id = "dm"
kind = "choice"                        # choice, text, bool or secret
label = { en = "Private messages from strangers", zh = "陌生人私聊" }
default = "pairing"
choices = [
    { value = "pairing", en = "Ask first", zh = "先问" },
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

### 登录：`login`

```toml
[channel.login]
text = { en = "Scan the code with Example Chat on your phone.", zh = "用手机上的示例聊天扫码。" }
verb = "chat.login"       # optional: what the login shows now
online = "chat.online"    # the event (data: online, user, reason, login)
```

账号等待登录时，前端显示 `text`（其中的 `{<id>}` 换成字段的值）。声明了 `verb` 时，会以主人的身份调用它，并把它的结果也显示出来：`qr`（一张图片，`data:` URL）、`url`（一个要打开的链接）、`text`（一行文字）。

`online` 事件带 `online: true` 时表示账号在线，`user` 是它在那里叫什么；断开过的同一个账号按这个名字接着用原来的对象。`online: false` 加 `login: false` 和 `reason` 表示登录被拒绝，对象里也会写明。没有 `login` 时只是一时断线，世界里没有变化。用 Python 写的 space 用 `harness.sdk.space_online` 这样上报。

### 群：`groups`

```toml
[channel.groups]
list = "chat.groups"          # -> {groups: [{group, name}]}: for a frontend, to choose from
member = "chat.membership"    # optional: the event that the account is in a group now or no longer (data: chat, member)
```

## 谁能进来：`admission`

空间把收到的每条消息都交出来，不管是谁发的；要它发到哪里就发到哪里。它不挡任何人。消息能不能进来由这个账号的对象决定：一个人或一个群已放行、等着参与者决定，或者被拒绝。等着的人说的话会留着，在放行之前不是消息，Agent 也读不到。

```toml
[channel.admission]           # which fields say how it is at first
way = "dm"                    # "pairing": others are asked about; "allowlist": nobody else; "open": everyone
people = "senders"            # a field with accounts, separated by commas; "*" is everyone
groups = "rooms"              # the same for groups
hears = "addressed"           # optional: of a group only what is `addressed` is heard at first
```

不写这张表时，陌生人的第一条消息要先问。

## 消息和通知

```toml
[channel.messages]
event = "chat.message"   # data: chat, from, name, text or blocks, message, addressed, group_name
reply = "chat.reply"     # object: the message; args {text, blocks}
send = "chat.send"       # object: the chat; args {text, blocks}
private = "private:"     # optional: what `chat` begins with for a private chat, the user follows
media = true             # optional: the verbs take `blocks`, whatever is no text
changed = "chat.changed" # optional: a message became another (data: chat, message, change, ...)

[channel.notifications]  # optional: what the service tells besides messages
event = "chat.notification"
said = ["comment"]       # the kinds, in `what` of the data, that are what somebody said
```

消息事件里，`chat` 是 `private:<user>`（或以 `private` 声明的前缀开头）时表示私聊，其余的都是群；`from` 是说话的账号；`addressed` 表示这条消息点名了这个账号，或者是发给它的；`message` 是 `reply` 的对象。`blocks` 是按 [Agent Client Protocol](https://agentclientprotocol.com/protocol/content) 的内容块写的整条消息，图片和文件带着内容；`harness.sdk.space_media` 可以读写它们。只收文字的渠道不写 `media`，带别的内容的消息就发不出去，并说明原因。

`changed` 事件说明某个 `chat` 里的一条 `message` 后来怎样了，写在 `change` 里：`edited` 带新的 `text`；`withdrawn` 表示撤回；`reaction` 带 `reaction`（文字），取消时加 `removed: true`。`from` 是做这件事的人，平台没说就不写。`send` 和 `reply` 的结果里也带上 `message`，别人对 Agent 发出的消息的反应才找得到那条消息。

通知的 `what` 在 `said` 里时，它是一条消息，数据和消息一样。其余的通知写进它说的那个东西里，留下 `text`、`title`、`url` 和 `body`。

## 那里有什么：`things` 和 `programs`

```toml
[channel.things.server]          # a kind of thing, by your own word

[channel.things.chat]
in = "server"                    # the kind it is in
acts = "chat.chat"               # the type of the vocabulary whose verbs are its programs
admits = true                    # who is admitted is a thing of this kind

[channel.things.message]
acts = "chat.message"

[channel.programs."chat.open"]   # more of a verb
gives = "chat"                   # its result is one more thing, of this kind
to = "address"                   # this argument names an account that something is said to
```

除了上面点名的那几个，词汇表里的每个动词都是它所作用的那种东西的程序，Agent 经路径调用。送来的数据用 `in` 说明在哪里，从最外面一层到最里面一层：`[{"kind": "server", "id": "s1", "name": "Tea"}, {"kind": "chat", "id": "group:7", "name": "#green"}]`。没有 `in` 时就在那一个 `chat` 里。只有来过东西的才是对象。不写 `things` 时只有一种：`chat`。

## 试一下

```bash
the-harness install ./example-chat          # the package's folder
the-harness channels kinds                  # the kind and its fields
the-harness channels add chat --dm pairing  # asks for the rest in a terminal
the-harness channels                        # the accounts, and who waits to come in
```

同样的步骤，页面用 `GET` 和 `POST /api/agent/channels`，Python 用 `Agent.channel_kinds()`、`channel_add()`、`channels()`（[Python API](/docs/zh-cn/extend/python-api/)）。
