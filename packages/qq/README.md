# qq

The `qq` package makes a QQ account a space the agent lives in: the groups it is in and its
private chats. It speaks the
[Agent Space Protocol](https://github.com/agent-space-protocol/agentspaceprotocol) itself (it
is not a worker behind the translation layer) and reaches QQ through a
[OneBot 11](https://github.com/botuniverse/onebot-11) implementation, such as NapCat, that has
logged in to the account and serves a forward WebSocket.

## Use

Log in to the account in the OneBot implementation (scan the QR code there), then connect it:

```bash
the-harness install qq
the-harness channels add qq --onebot ws://127.0.0.1:3001
```

`HARNESS_QQ_TOKEN` is OneBot's access token when it has one.

Who comes in is decided in the object of the account, `/App/qq` in the agent's world: whoever writes first
waits until you admit them (Settings › Channels, or `/channels` in the terminal chat), unless `dm` says otherwise.

| `dm` | Private messages from strangers |
| --- | --- |
| `pairing` (default) | asked about |
| `allowlist` | only those listed |
| `open` | anyone |

A group is admitted in the same way. A message is `addressed` if it is a private one, an @-mention
of the account, or a reply to its message. Pictures, voice, video and files go both ways.

Sending (`qq.send`, effect class `send`) and replying (`qq.reply`) end
with exactly one outcome: OneBot's `ok` is done, `async` is unknown (accepted, delivery not
confirmed), `failed` is failed, no receipt within 20 seconds or a lost connection is unknown,
and with no connection to OneBot it is refused (`qq.offline`) and nothing was sent.

## Without QQ

`python -m harness_qq.simulator --listen ws://127.0.0.1:3001` is a OneBot 11 simulator: lines
on its standard input make messages arrive (`group 123 456 @ hello`, `private 789 hi`) and
change how it answers (`mode silent` is a network that is gone). The tests use it.
