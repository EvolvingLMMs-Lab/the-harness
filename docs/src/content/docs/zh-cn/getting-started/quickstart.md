---
title: "快速开始"
description: "从安装到在你自己的电脑上完成一个任务：连接模型，给出任务，在它工作时补充消息，然后回放。"
---

这一页带你从刚装好走到完成一个任务。agent 在它自己的后台浏览器里工作（用 `--workspace browser` 指定），从不碰你的鼠标、键盘或窗口。你需要 Python 3.11 或更新版本、Google Chrome，以及下面任意一种：模型 provider 的 key、本机上的模型，或者这台电脑上已登录的 agent（Claude Code、Codex、Gemini CLI、Grok 等）。[模型和 provider](/docs/zh-cn/configure/models/) 列出了全部选项。

## 1. 安装并连接模型

```bash
npm install -g @lmmslab/harness   # 或： pip install the-harness
the-harness --workspace browser
```

第一次运行会先看这台电脑上有什么，并列出来：

```text
The Harness

Model source
❯ 1. Grok   can be installed
  2. Claude Code   not installed
  3. Codex   not installed
  4. Antigravity CLI   not installed
  5. More agents…
  6. Enter a key…
  ↑ ↓ to move · Enter to choose · Esc to leave
```

选一个可用的来源，或选 **Enter a key…** 粘贴密钥。**More agents…** 列出其他可用的 ACP Registry 条目。The Harness 会检查能否连上 agent，或让模型回答一个词。之后用 `/model` 换模型，用 `/effort` 调整推理强度。首次设置还可能询问每日额度和是否登录时启动。`the-harness setup` 重新走一遍，`the-harness model` 只换模型。

然后打开对话。下面的任务在网页上进行，agent 以文本读取页面，需要时再看画面；能读图的模型两样都能做。

## 2. 给它一个任务

输入：

```text
Go to python.org and find the newest stable Python release. Tell me its version
and the date it was released.
```

上面的命令已选好后台浏览器。首次使用可能需要安装 `browser` 包和运行环境。

它工作时，对话会逐步填满。每行前面是它来自 agent 的哪个部分：`model` 表示模型说的话和它写的程序，`e0` 表示这些程序的运行过程，`env` 表示浏览器。按 **ctrl+t** 在对话上方显示时间轴：一行是模型，一行是它的程序。模型那一行每次调用一个块，两次调用之间是空的；两行同时有块时，说明程序在运行的同时，模型正在考虑下一步。

## 3. 在它工作时补充消息

在它回答之前，输入：

```text
Also give me the link to the release notes.
```

你的消息会立即送到模型。正在运行的程序继续运行，agent 在下一步会考虑你的消息。如果想让它停下，按 **Esc**：这一回合停下，已经做完的保留，你的下一条消息从那里接着来。想换任务，直接说就行。详见[中途插话和接手](/docs/zh-cn/use/interrupt/)。

完成后，它会回答。回答结束的是它的这一轮，不是对话：它等待你的下一条消息，手里的东西都还在。输入另一个任务，或按两次 **Ctrl+C** 离开；对话会留在 session host 里，直到你用 `/end` 结束它。会话还在运行时，用 `the-harness sessions ls` 找到它的 ID，再用 `the-harness sessions attach ID` 回到它。

## 4. 从脚本做一个任务

```bash
the-harness run "What is the newest stable Python release? Answer with its version only." -p --workspace browser
```

`the-harness run` 做一个任务然后结束；`-p` 只打印答案，`--json` 把每个事件打印为一行 JSON。更多内容见[用 CLI 运行](/docs/zh-cn/use/cli/)。

## 5. 回看运行

使用 `the-harness replay RUN` 查看终端记录，或加上 `--json` 查看原始事件。

## 下一步

- [在终端里使用](/docs/zh-cn/use/terminal/)：终端里的按键、会话和子 agent。
- [让它学会一个环境](/docs/zh-cn/learn/learn-an-environment/)：让 agent 先学会一个应用或游戏，再在里面工作。
- [权限和隐私](/docs/zh-cn/configure/permissions/)：在让 agent 使用你自己的桌面之前阅读。
