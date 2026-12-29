---
title: "Write a chat channel"
description: "Declare a chat service as a channel: its fields, its login, who comes in, and what there is and can be done there."
---

A **channel** is a chat service an agent identity is reachable in: each
account that is connected is an object of the App in its world, `/App/<account>`, which contains the
conversations there, has what can be done there as its programs, and decides who comes in. The Harness
knows no chat service by name. A channel comes from a package, and everything the app, the
terminal chat and the command line ask and show when an account is connected comes from what
that package declares.

With no channel package installed, the list of kinds is empty, and every frontend says where
channels come from: `the-harness list --available` lists the registry's packages, `harness
install NAME` installs one. To start from a working local template, copy
[`examples/minimal-channel`](https://github.com/EvolvingLMMs-Lab/the-harness/tree/main/examples/minimal-channel)
in the repository.

## What a channel is

A channel is a [space](/docs/concepts/spaces/) the package serves, with one more table in
its declaration:

```toml
# spaces/chat.toml in the package
line = "An account of Example Chat"
entry = "example_chat.space:main"      # runs the space for one account

[channel]
name = { en = "Example Chat", zh = "示例聊天" }
about = { en = "One account of the Example Chat service", zh = "示例聊天服务的一个账号" }
serve = ["--config", "{config}", "--server", "{server}"]
```

The file's name is the kind (`chat` here). `serve` is what the entry is called with for one
account: `{config}` is the account's own file, `{account}` its name, `{identity}` the
identity it belongs to, and `{<id>}` the value of one of its fields. The entry also gets
`--owner IDENTITY` (who may take the owner role in the space) and prints `{"space":
"ws://..."}` once it listens, as every served space does.

A text is given in English and Chinese (`{ en = "...", zh = "..." }`); one string stands for
both.

## Connecting an account

The identity is chosen first by the frontend; the rest is declared.

### Fields: `fields`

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

A frontend draws one control for each field. The values go into the account's file
(`channels/<account>.json` in the identity's folder, next to `identity`). A `secret` is kept
with the credentials instead, never in that file, and reaches the entry in the environment
variable it names.

### Login: `login`

```toml
[channel.login]
text = { en = "Scan the code with Example Chat on your phone.", zh = "用手机上的示例聊天扫码。" }
verb = "chat.login"       # optional: what the login shows now
online = "chat.online"    # the event (data: online, user, reason, login)
```

While the account waits, a frontend shows `text` (with `{<id>}` of a field filled in). When
`verb` is declared, it is asked as the owner and its result is shown too: `qr` (an image as
a `data:` URL), `url` (a link to open), `text` (a line).

The `online` event says with `online: true` that the account is there, and with `user` what it is called;
the same account that was disconnected goes on in its object by that name. `online: false` with
`login: false` and a `reason` says that the login is refused, and the object says so too. Without
`login` it is only cut off for a while, and nothing in the world changes. A space in Python tells
it in this way with `harness.sdk.space_online`.

### Groups: `groups`

```toml
[channel.groups]
list = "chat.groups"          # -> {groups: [{group, name}]}: for a frontend, to choose from
member = "chat.membership"    # optional: the event that the account is in a group now or no longer (data: chat, member)
```

## Who comes in: `admission`

The space hands on every message it gets, whoever sent it, and sends wherever it is asked to. It holds
nobody back. Whether a message comes in is decided by the object of the account: a person or a group is
admitted, waits for a participant to decide, or is refused. What somebody said who waits is kept and is
no message until then, and the agent does not get it.

```toml
[channel.admission]           # which fields say how it is at first
way = "dm"                    # "pairing": others are asked about; "allowlist": nobody else; "open": everyone
people = "senders"            # a field with accounts, separated by commas; "*" is everyone
groups = "rooms"              # the same for groups
hears = "addressed"           # optional: of a group only what is `addressed` is heard at first
```

Without this table a stranger's first message is asked about.

## Messages and notifications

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

In a message event, `chat` is `private:<user>` for a private chat, or begins with what `private`
declares, and is anything else for a group; `from` is the account of who said it; `addressed` that it names the
account or is meant for it; `message` is what `reply` takes as its object. `blocks` is the message as content blocks of the
[Agent Client Protocol](https://agentclientprotocol.com/protocol/content), pictures and files with their content; `harness.sdk.space_media` reads and writes them.
A channel that takes only text leaves `media` out, and a message with something else is then not sent, with the reason.

The event `changed` says of a `message` in a `chat` what became of it, in `change`: `edited` with the new
`text`, `withdrawn`, or `reaction` with the `reaction` as text, and `removed: true` when it is taken
back. `from` is who did it, and is left out when the service does not say. Put `message` in the result of
`send` and `reply` too, and a reaction to what the agent sent finds it.

A notification whose `what` is among `said` is a message, with the same data. Every other is one of the news
of what it is about: its `text`, `title`, `url` and `body` are kept.

## What there is: `things` and `programs`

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

Every verb of the vocabulary, but those named above, is a program of the thing it is for, and the agent
calls it by its path. What comes says where it is with `in` in its data, from the outermost thing to the innermost:
`[{"kind": "server", "id": "s1", "name": "Tea"}, {"kind": "chat", "id": "group:7", "name": "#green"}]`. Without `in`, it is in the
one `chat`. Only what something came of is an object. Without any `things`, there is one kind, `chat`.

## Try it

```bash
the-harness install ./example-chat          # the package's folder
the-harness channels kinds                  # the kind and its fields
the-harness channels add chat --dm pairing  # asks for the rest in a terminal
the-harness channels                        # the accounts, and who waits to come in
```

The same steps are `GET` and `POST /api/agent/channels` for a page, and
`Agent.channel_kinds()`, `channel_add()`, `channels()` in
Python ([Python API](/docs/extend/python-api/)).
