---
title: "带走身份"
description: "把 agent 身份作为包或角色卡分享，领养别人分享的身份，用口令备份，搬到另一台电脑，以及从 OpenClaw 或 Hermes 把 agent 带过来。"
---

身份是一个文件夹（[保留 agent 身份](/docs/zh-cn/use/identities/)），所以可以带走。五条命令覆盖这些事，在应用（自定义 › 概览）和 Python（`harness.sdk.Agent`）里含义相同：

| 命令 | 做什么 | 它的密钥和凭据 |
|---|---|---|
| `the-harness agent share ID --to PLACE` | 分享名字、头像和说明它是谁的那段文字 | 永远不带 |
| `the-harness agent adopt SOURCE` | 用别人分享的身份新建一个身份 | 新的密钥 |
| `the-harness agent backup ID` | 完整备份，用口令加密 | 带上，加密 |
| `the-harness agent restore FILE` | 在这台电脑上恢复备份 | 恢复回来 |
| `the-harness agent retire ID` | 搬走后在这台电脑上停下它 | 留着，不再使用 |

## 分享身份

```sh
the-harness agent share default --to github:you/yu-agent
```

包里有名字、头像，以及说明这个 agent 是谁的那段文字（如果给过它）。私钥、渠道凭据、模型 key、对话、记忆、行为树、日历和花费记录永远不带。

发送之前，命令逐个文件打印所有将要公开的文字，然后问 `Publish? [y/N]`。其中你的主目录换成 `~`。只要其中出现模型 key 或渠道 token，分享就停下，并说明是哪个文件。检查过输出的脚本可以给 `--yes`。

`--to` 和 [`the-harness share`](/docs/zh-cn/learn/while-working/) 接受的写法一样：

- `github:OWNER/REPO` 或 `github:OWNER/REPO#FOLDER`：它新建的仓库默认是**私有**的，给 `--public` 才公开。
- `git:URL#FOLDER`：任何 git 远端。
- `USER@HOST:FOLDER`：用 scp 复制的归档。
- 这台电脑上的文件夹或 `.tar.gz` 文件。

包的 `package.toml` 声明 `[provides] identity`，README 里写着领养它的那一行命令。

### 角色卡

```sh
the-harness agent share default --card --to yu.png
the-harness agent share default --card --to yu.json
```

`--card` 写出一张带有名字和那段文字的 Character Card V3：JSON，或者嵌在头像 PNG 里（需要有头像）。

## 领养身份

```sh
the-harness agent adopt github:friend/study-buddy
the-harness agent adopt ./study-buddy.tar.gz --id buddy
the-harness agent adopt card.png
```

领养得到的是一个**新身份**：新的 id（取自它的名字，或用 `--id` 指定）、新的密钥对，以及身份文件夹里记着来源的 `adopted.json`。它有对方的名字、头像和那段文字；文字是它记忆里的第一条记录，模型每次被唤醒都会看到。包或角色卡里的其他东西都不取用，也不会执行其中的任何内容。

## 备份和恢复

```sh
the-harness agent backup default -o yu.harness-backup
```

备份包含整个身份：它的世界（对话、记忆、行为树、日历、工作区）、工作目录里的文件（不管目录在哪里）、附件、花费记录、它的私钥和渠道凭据。模型 key 是所有身份共用的，只有加 `--with-keys` 才带上。它会两次询问口令；脚本设置 `HARNESS_BACKUP_PASSPHRASE`。请把文件保管好：拿到文件和口令的人就能成为这个身份。

文件只用标准库加密：scrypt 由口令和随机盐派生两把密钥，计数器模式的 HMAC-SHA256 负责加密，覆盖整个文件的 HMAC-SHA256 校验值在解密之前先检查。口令错误或文件被改动时整个拒绝，什么也不写。

```sh
the-harness agent restore yu.harness-backup
```

恢复时询问口令，用相同的 id 和相同的密钥放回身份，补上备份里有、这台电脑还没有的模型 key，并列出需要重新登录的渠道。这里已经有同 id 的身份时会拒绝，除非给 `--replace`；原来那个会保留在 `agents/.ID.before-restore-TIME`，它的私钥在其中的 `key.json`。

为它选定过的工作目录是空的或者不存在时，放回那里；否则它的世界放在身份自己的文件夹里。

## 搬到另一台电脑

两台电脑之间没有协调者，所以搬家是一次明确的操作：

1. 在旧电脑上：`the-harness agent backup default -o yu.harness-backup`。
2. 在新电脑上：`the-harness agent restore yu.harness-backup`，然后重新登录它的渠道。很多聊天渠道同一账号只能在一处在线，所以旧电脑的连接会掉线。
3. 在旧电脑上：`the-harness agent retire default`。

retire 会在身份文件夹里写下 `retired.json`。常驻服务不再启动它，正在运行的主机会暂停它，之后在那台电脑上再打开它（`the-harness agent`、`the-harness --identity`、app、`Agent("default")`）都会提示它已搬走。它的文件保留。在那台电脑上恢复一份备份就能把它带回来。

它的工作区也会带过去：位置，以及在那里执行过的命令。文件夹本身不带。在新电脑上重新连接它们。

如果只是想换模型：在输入框旁边、它的概览页，或者用 `/model` 选另一个。其他都不变。

## 从 OpenClaw 或 Hermes 带过来

```sh
the-harness agent import openclaw
the-harness agent import hermes ~/.hermes/profiles/coder
```

不给文件夹时，它读取两者各自存放 agent 的位置：OpenClaw 的工作区（`OPENCLAW_WORKSPACE_DIR`，否则 `~/.openclaw/workspace`）和 Hermes 的 profile（`HERMES_HOME`，否则 `~/.hermes`）。第一次打开应用时的“带过来”做的是同一件事。

| 来源 | 带过来的 |
|---|---|
| OpenClaw | `IDENTITY.md` 里的名字；`SOUL.md` 和 `AGENTS.md` 的文字，作为说明它是谁的那段文字 |
| Hermes | `profile.yaml` 里的显示名；`SOUL.md` 的文字 |

它的记忆和技能不带过来。配置、`.env`、`auth.json`、OpenClaw 的 `credentials/` 和 Hermes 的平台状态从不读取，所以不会带来任何渠道 token 或 key，同一个 token 也不会同时被两个 agent 使用。完成后它会建议先停掉原来的 agent（`openclaw gateway stop`、`hermes gateway stop`），再把它的渠道接到新身份上。

## 在 Python 里

```python
from harness.sdk import Agent

yu = Agent("default")
yu.share("./shared", confirm=lambda preview: True)
yu.backup("yu.harness-backup", "a long passphrase")
buddy = Agent.adopt("github:friend/study-buddy")
Agent.restore("yu.harness-backup", "a long passphrase")
```

`share` 只有在 `confirm(preview)` 返回真时才发送；预览的 `texts` 列出每一段公开的文字。

## 早期版本的数据

旧版本的身份第一次在这个版本里继续时，它原有的东西会进入它的世界，只进一次（[旧版本的身份](/docs/zh-cn/use/identities/#旧版本的身份)）。每一个原文件都保留，所以早期版本仍然能用。其余的：

| 早期数据 | 去向 |
|---|---|
| `$HARNESS_HOME/libraries` 里的全局库 | 保持全局，任务使用它们 |
| 身份以前的行为树和技能 | 作为文件留着，不再读取 |
| `the-harness agent "一句话"` | `the-harness agent say "一句话"`；旧写法在一个版本内仍可用 |
