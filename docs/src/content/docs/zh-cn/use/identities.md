---
title: "保留 agent 身份"
description: "给 agent 一个长久的名字，说明它是谁，让多个身份互不相干，并选择某条命令或终端对话以哪个身份运行。"
---

**身份**是一个长久存在的 agent：它的名字、它是谁、它记得的事、它的对话和行为树（[Ghost Bot](/docs/zh-cn/concepts/resident-agent/)）。身份由可选的 `agent` 包提供，第一次使用 `the-harness agent` 时会自动安装。

## 第一个身份

没有自动出现的身份，第一个和之后的每一个都这样新建：首次使用时，应用和终端都先问模型，再新建它。也可以在这里新建，然后和它说话：

```sh
the-harness agent new --name "Nova"
the-harness agent say "Remember that pull requests are written in English"
the-harness agent
```

`the-harness agent say` 发一条消息并打印回来的内容；只输入 `the-harness agent` 会从终端逐行读取消息。旧写法 `the-harness agent "一句话"` 在一个版本内仍然可用，并提示改用 `say`。

## id 和名字

每个身份有一个 **id** 和一个**显示名**。id 由字母、数字、`_` 和 `-` 组成，是文件夹名，创建后不能改。显示名可以用任何语言，随时可改：

```sh
the-harness agent new work --name "工作助手"
the-harness agent rename "小林" --identity work
the-harness agent list
```

新身份可以带一段说明它是谁的文字：`--text "..."`。它是记忆里的第一条记录，模型每次被唤醒都会看到。`--style`、`--disposition`、`--traits` 等人设选项会写出这段文字（`the-harness agent new --help` 里有全部选项）；`--card FILE` 从角色卡（Character Card V3、V2 或 V1，`.png` 或 `.json`）里取：名字，描述、性格和 system prompt，PNG 角色卡还提供头像。角色卡的其他字段忽略。

`--work-directory 文件夹` 选定它的工作目录：一个空的或还不存在的文件夹。选定后不能改；不选就是身份文件夹里的 `world`。`--workspace 文件夹` 连接一个它干活的文件夹，`--limit` 是它的模型 24 小时内的上限，`--model` 和 `--avatar` 是它的模型和形象。

应用（**新建伙伴**）、终端聊天（`/agent`，再按 `n`）和 `the-harness agent new` 的字段相同，建出来的 agent 也相同。

## 命令作用于哪个身份

每条命令都只作用于一个身份。`--identity ID` 指定；不指定时用当前身份，当前身份由 `the-harness agent use ID` 选定。只有一个身份时就是它。有多个身份且都没选时不会去猜：在终端里命令会先问你用哪个，在脚本里会报错并说明要给什么。

```sh
the-harness agent use work
the-harness agent about
the-harness --identity work
```

装了 `agent` 包以后，`the-harness`（终端聊天）打开的也是某个身份的对话：状态行显示身份的名字。

## 身份文件夹

每个身份在 `$HARNESS_HOME/agents/ID/`（`~/.cache/harness/agents/ID/`）：

| 文件 | 内容 |
|---|---|
| `world/` | 它的世界，也就是它的工作目录，除非创建时选了别的文件夹：它的文件，以及 `.harness-world/` 里的对话、日历、工作区、记忆和行为树 |
| `sessions/` | 消息的附件 |
| `identity.json`、`IDENTITY.md` | 公钥、格式版本和选定的工作目录；名字 |
| `settings.toml` | 它自己的设置 |
| `places.json`、`channels/` | 它在聊天平台上的账号 |
| `usage/` | 它的花费 |

工作目录里的文件你可以随意打开。其中的 `.harness-world` 不是拿来编辑的：告诉 agent，或者用应用、终端聊天、命令行。一个工作目录不会和另一个身份的相同，也不会一个在另一个里面，也不会是接成工作区的文件夹；一个身份看不到另一个的记忆和对话。

选定的工作目录所在的磁盘没有接上时，这个身份不启动，并说明缺了哪个文件夹。

每个身份还有一对密钥，环境用它来认出这个身份。私钥放在身份文件夹旁边，只有你能读，永远不会进入分享包。你不需要管理它；`the-harness agent about -v` 显示它的指纹。

## 一个身份只在一处活着

一个身份同一时间只在一个会话 host 里运行。同一台电脑、同一个数据目录下的第二个终端或 app 会接入同一个身份；在第一个还在运行时从另一个数据目录打开它会被拒绝，并说明是哪个进程、哪个目录占着它。那个进程结束后（包括崩溃），身份就空出来了。

## 旧版本的身份

旧版本的身份第一次在这个版本里继续时，它原有的东西会进入它的世界：你们在主对话里说过的话和附件、它在已连接平台的私聊里收到和说过的话、它的记忆、`SOUL.md` 和 `USER.md` 的文字、日历、订阅，以及连接过的文件夹和机器（成为[工作区](/docs/zh-cn/concepts/resident-agent/#工作区)）。

它的文件会进到工作目录里。如果设置里为它指定过别的文件夹，就从那里复制过来；那个文件夹保持原样，不再属于这个 agent。想让 agent 继续在那里做事，把它接成工作区。

和它的其他对话、群、工具调用、以前的行为树和技能不会带进来。文件保持原样。

## 删除身份

```sh
the-harness agent delete work
```

它会说明将删除什么，并要求你输入 id 确认；脚本里用 `--yes`。删除会移除文件夹、它的世界和密钥，无法撤销。如果工作目录是选定的，里面 agent 的文件会留下。

## 从命令行和它说话

和应用、终端聊天里的是同一个对话：

```bash
the-harness agent say "Tidy the notes folder"            # 打印它的回答
the-harness agent say "and then the photos" --no-wait    # 发出就返回
the-harness agent say "What changed?" --workspace papers # 关于某个工作区
the-harness agent stop                                   # 停下它正在为这个对话做的事，和 Esc 一样
the-harness agent chats                                  # 主对话，以及已连接平台上的对话
the-harness agent branch                                 # 各条消息和它们的编号
the-harness agent branch 12 "换一种做法"                   # 从其中一条分支，以这句话开始
the-harness agent pause                                  # 暂停；发给它的消息等到继续时才送达
the-harness agent resume
the-harness agent tree                                   # 它的行为树
the-harness agent blackboard                             # 行为树据以判断的各项，现在的值
the-harness agent memory -q ferry                        # 记忆里含有某个词的记录
the-harness agent requests                               # 等你同意的请求，以及哪些已经允许
```

同意与否在应用或终端聊天里定，没有命令能代你同意。

它的工作区：

```bash
the-harness agent workspaces                             # 有哪些，状态怎样
the-harness agent workspaces connect ~/papers
the-harness agent workspaces connect ada@build:~/repo    # 在一台通过 SSH 连接的机器上
the-harness agent workspaces show papers                 # 关于它的消息和它的命令
the-harness agent workspaces disconnect papers
```

停下会中断正在进行的模型调用；已经做完的保留。身份自己的设置用 `the-harness config ... --identity ID` 读写（[设置](/docs/zh-cn/reference/settings/#agent)）。

## 在 Python 里

`harness.sdk.Agent` 和命令一一对应：

```python
from harness.sdk import Agent

work = Agent.new("work", name="工作助手")
print(work.say("What do you remember about me?")["answer"])
Agent.use("work")
print(Agent().name, Agent.list())
```

不带 id 的 `Agent()` 是当前身份；有多个身份又没有选定时会抛出错误。

各个前端做的每件事都走同一组方法：

```python
work = Agent("work")
work.say("and then the photos", wait=False)       # {"chat": "main", "message_id": 路径}
work.chat()["records"], work.chat()["live"]       # 消息，以及它现在在做什么
work.stop()
work.chats(q="ferry"); work.choose_model("openrouter/some-model", effort="high")
work.behavior_tree(); work.blackboard(); work.memory("ferry")
work.usage("week"); work.settings(); work.quota(limit=3)
work.calendar_add("Call Lin", "2026-12-01T15:00"); work.calendar_update(entry, until="2026-12-01T16:00")
work.calendar_remove(entry); work.calendar_restore()
Agent.channel_kinds(); work.channel_add("chat", dm="pairing"); work.channels()
```
