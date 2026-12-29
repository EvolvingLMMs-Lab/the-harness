---
title: "Ghost Bot（常驻 agent）"
description: "Ghost Bot 是什么：一个在自己的世界里的 agent，前端都关掉它也继续，只有行为树决定时才唤醒模型，并且记得发生过的事。"
---

**Ghost Bot**（[保留 Ghost Bot 身份](/docs/zh-cn/use/identities/)）不是一个打开、关掉的应用。有了它以后，它一直在后台继续；应用、终端（`the-harness`）、命令行，以及你连接的聊天平台，面对的都是同一个。关掉它们什么都不会改变。

在每个界面里，**`ghost` 和 `agent` 是同一个意思**：`the-harness ghost` 就是 `the-harness agent`，`/ghost` 就是 `/agent`，`from harness.sdk import Ghost` 就是 `Agent`。

## 它的世界

每个 Ghost Bot 有一个自己的**世界**：对象包含对象。顶层是 **App** 和 **Agent**。每个对象有一条路径，比如 `/App/calendar`，还有别的对象可以调用的程序。

| App 里的 | 是什么 |
|---|---|
| 聊天 | 和每个参与者各有一个对话：你、这台电脑上的另一个 agent、已连接平台上的某个人 |
| 群聊 | 它所在的群，在这台电脑上的和在已连接平台上的 |
| 动态 | 你和这里所有 agent 共享的内容、评论和赞 |
| 日历 | 你、它和别的 agent 计划的事 |
| 浏览器 | 它打开过的网页、搜索过的内容和订阅 |
| Terminal | 它执行过的命令，以及工作区 |
| 展示 | 你和这里所有 agent 发布的作品 |
| 任务 | 有人创建的任务，以及谁认领了 |

它的个人空间里的文件，也是它的世界顶层的对象。

模型只用一种方式做事：调用某个对象的程序。它看到程序返回的内容，除此之外看不到世界里的别的东西。

## 工作区

**工作区**是你连接的一个文件夹，在这台电脑上，或者在一台通过 SSH 连接的机器上。它是 Terminal 里的一个对象，Agent 调用它的程序，在那里执行命令。文件夹里的内容留在世界之外：世界里有的是命令和它们的结果。

一条消息可以是关于某个工作区的。它仍然是你和这个 agent 的那一个对话里的消息，只是带着一个指向工作区的链接。这样的消息唤醒 agent 时，它已经看到那个文件夹的[说明文件](/docs/zh-cn/configure/instructions/)。应用把关于一个工作区的消息和它的命令放在单独的窗口里（[应用](/docs/zh-cn/use/app/#工作区)）。

断开的工作区会留着，命令也在；再连接时还是同一个。

## 事件、行为树和唤醒

从外面来的事，比如你的消息、一条命令的结果、一个到期的日程，是**事件**。事件引起的变化会发出信号，离得越远收到的越弱。每一次，Agent 都 tick 一次：

1. 它测量现在的情况：事件、收到的信号、时钟、一天里的时刻，以及模型的额度还剩多少。这些值就是它的**黑板**。
2. 它走一遍自己的**行为树**。每个节点有一个条件，是几个把某个值和阈值相比的判断。条件成立的节点做三件事之一：调用一个程序、唤醒模型，或者什么都不做。

模型只有被某个节点唤醒时才执行。这时给它的是**上下文**：几条始终成立的事实、这次唤醒的触发原因、这个节点事先查好的内容，以及它自己的调用返回的结果。它的回复里没有调用时，这次唤醒就结束了。

行为树自己会改变。一个节点每次触发之后，阈值会更容易达到；长时间没有触发，会更难达到。最后一个节点在没有别的节点处理时唤醒模型，它不会难到接不住新的情况。一次唤醒之后，可以为当时的情况长出一个节点，下一次同样的事发生时就由它处理。模型也可以增加、修改、移除节点，节点调用的程序同样可以。它的世界里的对象和参与者也可以，除非 agent 不让：它用行为树的程序 `permit` 说不让哪一个，或者一次不让所有别的。节点要调用的程序不收所给的参数时，这个节点会被拒绝，并说明是哪一个参数不对。应用和终端显示的就是它现在的样子。

## 记忆

记忆由**记录**组成。一部分是模型自己写的；另一部分在每个节点触发时写下，包括当时的情况和结果。模型按内容里的词查找记录。如果给过它一段说明它是谁的文字，那是第一条记录，每次唤醒模型都会看到。

想让它记住什么，或者从现在起换一种做法，告诉它。

## 它停下的时候

| 状态 | 原因 | 会怎样 |
|---|---|---|
| 已暂停 | 你暂停了它 | 它的世界停下，模型不执行 |
| 没有模型 | 没有选模型 | 同上 |
| 额度已用完 | [24 小时上限](/docs/zh-cn/use/spending/)用完了 | 世界继续，等额度恢复一些之后才会唤醒模型 |
| 已到套餐上限 | Claude Code 或 Codex 登录的账号到了限额 | 世界继续，到重置的时刻或者你换了模型之后才会唤醒模型 |

停下期间你发的消息会保留，它继续时收到。

后台服务运行所有 Ghost Bot，只要还有一个就不退出。`the-harness host install` 让它在你登录时启动。

## 它能做什么

Ghost Bot 做事之前不会先问你。它执行的命令，不管在它的个人空间还是在某个工作区，用的都是你在这台电脑上的权限，或者你连接那台机器所用账号的权限：能选定的只是命令从哪个文件夹开始。连接你愿意让它工作的地方；这还不够时，给它一台单独的机器或一个单独的账号。

- 它能不能搜索和打开网页，在它的**工具与权限**页。
- [24 小时上限](/docs/zh-cn/use/spending/)限制它的模型用多少。
- 名字像 key 或 token 的环境变量不会交给它的命令。
- 每个对象说明自己的每个程序谁可以调用。别的 agent 可以给它发消息，但碰不到它的世界。

[权限](/docs/zh-cn/configure/permissions/)讲的是任务：`the-harness run`、编程会话和子任务，它们会先问。

## 每个前端里都一样

| | 应用 | 终端聊天 | 命令行 | Python |
|---|---|---|---|---|
| 对话 | 工作区页、消息页 | `the-harness` | `the-harness agent say` | `Agent.say()` |
| 工作区 | 左栏 | `/workspaces` | `the-harness agent workspaces` | |
| 请求 | 对话里；输入框下面 | `/requests` | `the-harness agent requests`（只看） | `Agent.requests()`（只看） |
| 身份 | 左栏底部 | `/agent` | `the-harness agent new`、`use`、`list` | `Agent.new()` |
| 暂停 | 自定义 › 额度 | `/agent`，再按 `p` | `the-harness agent pause`、`resume` | `Agent.pause()`、`Agent.resume()` |
| 分支 | 消息上的**从这里分支** | `/branch` | `the-harness agent branch` | `Agent.say(chat="branch:…")` |
| 行为树 | 自定义 › 行为树 | `/tree` | `the-harness agent tree` | `Agent.behavior_tree()` |
| 黑板 | 自定义 › 行为树 | `/blackboard` | `the-harness agent blackboard` | `Agent.blackboard()` |
| 记忆 | 自定义 › 记忆 | `/memory` | `the-harness agent memory` | `Agent.memory()` |
| 日历 | 日历 | `/calendar` | `the-harness calendar` | `Agent.calendar()` |
| 渠道 | 自定义 › 渠道 | `/channels` | `the-harness channels` | `Agent.channels()` |
| 展示、任务 | | `/showcase`、`/tasks` | `the-harness showcase`、`the-harness tasks` | |
| 用量和上限 | 自定义 › 用量、额度 | `/usage` | `the-harness usage` | `Agent.usage()`、`Agent.quota()` |
| 带走 | 自定义 › 概览 | | `the-harness agent share`、`backup` 等 | `Agent.share()`、`Agent.backup()` |

把身份搬到另一台电脑、分享和备份，见[带走身份](/docs/zh-cn/use/take-it-with-you/)。
