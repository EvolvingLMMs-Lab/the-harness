---
title: "Contributor Start Here"
description: "各子系统的实时工作队列，将尚未被认领（`-linked:pr`）的任务与已有开放 PR 的任务分开展示，以及如何认领并提交 Pull Request。"
---

本面板将贡献者引导至 **The Harness 与 Ghost Bot** 中信号最强的工作队列。每一行都将**尚未被认领（`-linked:pr`）**的工作与已有开放 PR（`linked:pr`）的工作分开，避免重复他人努力。

- 社区聊天与实时协调：[Discord](https://discord.gg/JbxU88aZyZ) · [WeChat](https://agent.lmms-lab.com/wechat/?lang=zh) · [QQ](https://agent.lmms-lab.com/qq/?lang=zh)
- 设计对齐与提案：[GitHub Discussions](https://github.com/EvolvingLMMs-Lab/the-harness/discussions)

## 1. 快速入门队列

| 队列 | 全部 | 已关联 PR | 未认领（在此处认领） | 适合在此处的任务 |
| --- | --- | --- | --- | --- |
| 开放贡献 | [全部](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22open-for-contribution%22) | [已关联 PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22open-for-contribution%22) | [未认领](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22open-for-contribution%22) | 待讨论与认领的生态系统、产品、文档和 Cookbook 问题。 |
| 频道与空间集成 | [全部](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22channel-request%22) | [已关联 PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22channel-request%22) | [未认领](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22channel-request%22) | 新聊天频道（Slack、DingTalk、Matrix 等）与外部空间（Email 等）。Telegram、Discord、Feishu 和 QQ 已交付。 |
| 可开发 | [全部](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22ready-for-dev%22) | [已关联 PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22ready-for-dev%22) | [未认领](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22ready-for-dev%22) | 设计已获批准的分级 Bug 与范围明确的增强功能。 |
| 开放 RFC（`needs-rfc`） | [全部](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+label%3A%22needs-rfc%22) | [已关联 PR](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+linked%3Apr+label%3A%22needs-rfc%22) | [未认领](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22needs-rfc%22) | 核心架构讨论：在编写代码前先评论设计方案。 |

## 2. 活跃生态与产品跟进项

- **新频道与空间**：Slack Socket Mode (#695)、DingTalk Stream Mode (#696)、Matrix (#697)、IMAP/SMTP 邮件空间 (#698)
- **桌面应用与 CI**：Skill Tree Git 时间轴抽屉 + SVG/PNG 导出 (#694，跟踪 #627)
- **示例与 Cookbook**：生长行为树与技能 Cookbook 示例 (#693)
- **多语言（i18n，#651）**：README 社区翻译 (#653)、文档社区语言回退与网站词典 (#654)
- **核心/主机**：统一登录 shell PATH 注水 (#534)

## 3. 按子系统

| 区域 | 路径 | 未认领的任务 |
| --- | --- | --- |
| 核心运行时、CLI、SDK | `src/harness/` | [未认领 `area:core`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Acore%22) |
| Ghost Bot 运行时、行为树、内存、Commons | `packages/agent/` | [未认领 `area:agent`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Aagent%22) |
| 桌面 Web UI 与 Tauri 外壳 | `packages/app/` | [未认领 `area:app`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Aapp%22) |
| 终端 TUI | `src/harness/tui/` | [未认领 `area:tui`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Atui%22) |
| 频道、空间与软件包 | `packages/` | [未认领 `area:packages`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Apackages%22) |
| L4 安全与安保 | `src/harness/runtime/safety/`，`packages/agent/` | [未认领 `area:security`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Asecurity%22) |
| 文档与翻译 | `docs/` | [未认领 `area:docs`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Adocs%22) |
| CI、测试与打包 | `.github/`，`tools/`，`tests/` | [未认领 `area:ci`](https://github.com/EvolvingLMMs-Lab/the-harness/issues?q=is%3Aissue+is%3Aopen+-linked%3Apr+label%3A%22area%3Aci%22) |

## 4. 认领并提交 PR

1. **首次贡献者：先评论，再等待指派。** 检查 `-linked:pr`，对问题简要说明你的方法（用你自己的话），等待维护者**指派**你后再开 PR。首次贡献者最多同时保留 **1 个开放 PR**。已有合并提交的回归贡献者可免除指派门禁。
2. **本地搭建（3 分钟）**：
   ```bash
   git clone https://github.com/EvolvingLMMs-Lab/the-harness && cd the-harness
   pip install -e ".[dev]"
   the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
   ```
3. **与 CI 使用的完全相同的运行器在本地验证**：
   ```bash
   python tools/dev_check.py
   ```
4. **提交一个聚焦的 PR**：引用 `Fixes #<issue>`，附带可验证的本地测试输出，新增 `changes/<slug>.md` 变更说明（仅文档、测试或 CI 变更可省略），并在审阅并理解每一行修改后，披露任何 AI 编程协助。

> **质量与防拙劣作品标准**：在所有者指导下审阅每一行代码，AI 工具是受欢迎的。拙劣作品（未经测试但看似可行的变更、编造的失败模式，或将问题重述为“已完成”）不可接受。请提供具体复现案例或测试输出，而非总结。
