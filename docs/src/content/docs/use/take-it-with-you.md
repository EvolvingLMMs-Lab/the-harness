---
title: "Take an identity with you"
description: "Share an agent identity as a package or a character card, adopt one someone shared, back it up with a passphrase, move it to another computer, and bring an agent over from OpenClaw or Hermes."
---

An identity is a folder ([Keep agent identities](/docs/use/identities/)), so it can travel.
Five commands cover it, each with the same meaning in the app (Customize › Profile) and in
Python (`harness.sdk.Agent`):

| Command | What it does | Its key and credentials |
|---|---|---|
| `the-harness agent share ID --to PLACE` | shares its name, its avatar and the text that says who it is | never go |
| `the-harness agent adopt SOURCE` | makes a new identity from a shared one | a new key |
| `the-harness agent backup ID` | a full backup, encrypted with a passphrase | go, encrypted |
| `the-harness agent restore FILE` | restores a backup on this computer | come back |
| `the-harness agent retire ID` | stops it on this computer after it moved | stay, unused |

## Share an identity

```sh
the-harness agent share default --to github:you/yu-agent
```

The package carries the name, the avatar, and the text that says who the agent is, if it was given one. The private key, channel
credentials, model keys, conversations, memory, behavior tree, calendar and spending never go.

Before anything is sent, the command prints every text that will become public, file by
file, and asks `Publish? [y/N]`. Your home folder in it becomes `~`. If a
model key or a channel token appears in any of it, the share stops and says which file holds
it. A script that has checked the output gives `--yes`.

`--to` takes what [`the-harness share`](/docs/learn/while-working/) takes:

- `github:OWNER/REPO` or `github:OWNER/REPO#FOLDER`: a repository it creates is **private**
  unless you give `--public`.
- `git:URL#FOLDER`: any git remote.
- `USER@HOST:FOLDER`: an archive copied with scp.
- a folder or `.tar.gz` file on this computer.

The package's `package.toml` declares `[provides] identity`, and its README holds the line
that adopts it.

### A character card

```sh
the-harness agent share default --card --to yu.png
the-harness agent share default --card --to yu.json
```

`--card` writes a Character Card V3 with the name and the text: as JSON, or inside the avatar PNG (which needs an avatar).

## Adopt an identity

```sh
the-harness agent adopt github:friend/study-buddy
the-harness agent adopt ./study-buddy.tar.gz --id buddy
the-harness agent adopt card.png
```

Adopting gives a **new identity**: a new id (from its name, or `--id`), a new key pair, and
`adopted.json` in its folder saying where it came from. It has the name, the avatar and the text of the other; the text is the first record of
its memory, and the model is given it each time it wakes. Nothing else of a package or a character card is taken, and nothing in it is executed.

## Back up and restore

```sh
the-harness agent backup default -o yu.harness-backup
```

The backup holds the whole identity: its world with the conversations, the memory, the behavior tree, the calendar and the workspaces,
the files in its work directory, wherever that is, the attachments, its spending record, its private key and its channel credentials.
The model keys are shared by all identities and go only with `--with-keys`. It asks for a
passphrase twice; a script sets `HARNESS_BACKUP_PASSPHRASE`. Keep the file private: anyone
with it and the passphrase can be this identity.

The file is encrypted with the standard library only: scrypt derives two keys from the
passphrase and a random salt, HMAC-SHA256 in counter mode encrypts, and an HMAC-SHA256 tag
over the whole file is checked before anything is decrypted. A wrong passphrase or a changed
file is refused as a whole and nothing is written.

```sh
the-harness agent restore yu.harness-backup
```

Restoring asks for the passphrase, puts the identity back with the same id and the same key,
adds model keys it holds that this computer does not have yet, and lists the channels to log
in to again. An identity of the same id already here is refused unless you give `--replace`;
the one that was there is kept aside in `agents/.ID.before-restore-TIME`, with its private key in `key.json` there.

A work directory that was chosen for it is used again if it is empty or not there; else the world is in the identity's own folder.

## Move to another computer

Two computers have no coordinator, so moving is explicit:

1. On the old computer: `the-harness agent backup default -o yu.harness-backup`.
2. On the new computer: `the-harness agent restore yu.harness-backup`, then log in to its
   channels again. Many chat channels allow an account online in one place, so the old
   computer's connection drops.
3. On the old computer: `the-harness agent retire default`.

Retiring writes `retired.json` in the identity folder. The resident service no longer starts
it, a running host pauses it, and opening it there afterwards (`the-harness agent`, `harness
--identity`, the app, `Agent("default")`) says it has moved. Its files stay. Restoring a
backup on that computer brings it back.

Its workspaces come with it: their paths and what was executed there. The folders themselves do not. On the new computer, connect them again.

To change the model instead, pick another one beside the composer, on its Profile page, or with `/model`. Everything else stays.

## Bring an agent over from OpenClaw or Hermes

```sh
the-harness agent import openclaw
the-harness agent import hermes ~/.hermes/profiles/coder
```

Without a folder it reads where each keeps its agent: OpenClaw's workspace
(`OPENCLAW_WORKSPACE_DIR`, else `~/.openclaw/workspace`) and the Hermes profile (`HERMES_HOME`,
else `~/.hermes`). The first opening of the app offers the same as "bring it over".

| From | What comes over |
|---|---|
| OpenClaw | the name in `IDENTITY.md`; the text of `SOUL.md` and `AGENTS.md`, as the text that says who it is |
| Hermes | the display name in `profile.yaml`; the text of `SOUL.md` |

Its memory and its skills do not come over. Configuration, `.env`, `auth.json`, OpenClaw's `credentials/` and Hermes's platform
state are never read, so no channel token or key comes along and one token is never used by
two agents at once. Afterwards it suggests stopping the original agent (`openclaw gateway
stop`, `hermes gateway stop`) before you connect its channels to the new identity.

## In Python

```python
from harness.sdk import Agent

yu = Agent("default")
yu.share("./shared", confirm=lambda preview: True)
yu.backup("yu.harness-backup", "a long passphrase")
buddy = Agent.adopt("github:friend/study-buddy")
Agent.restore("yu.harness-backup", "a long passphrase")
```

`share` sends nothing unless `confirm(preview)` returns true; the preview lists every public
text under `texts`.

## Data from earlier versions

The first time an identity of an earlier version goes on in this one, what it had comes into its world, once
([Identities from an earlier version](/docs/use/identities/#identities-from-an-earlier-version)). Every original file stays, so the
earlier version still works. The rest:

| Earlier data | Where it goes |
|---|---|
| global libraries in `$HARNESS_HOME/libraries` | stay global; tasks use them |
| the identity's earlier behavior tree and skills | stay as files and are not read |
| `the-harness agent "TEXT"` | `the-harness agent say "TEXT"`; the old form works for one release |
