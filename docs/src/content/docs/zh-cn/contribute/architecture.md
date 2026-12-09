---
title: "理解整体架构"
description: "了解四层运行时模型、模块化扩展包、公开 SDK 边界与多前端共享架构。"
---

The Harness 将轻量的标准库 Python 核心与模块化扩展包彻底解耦，让社区开发者可以在不触动核心的前提下安全地扩展能力。

## 四层架构

每一次任务与常驻 Agent 运行都由四个协作层组成，由 tick 统一调度并在环境边界执行安全隔离：

| 层级 | 职责 |
| --- | --- |
| **语言模型** | 按需推理、规划、开放式探索、编写技能并演化生长行为树。 |
| **程序与学到的策略** | 经过自测的本地技能与有界程序，无需调用模型即可执行重复任务。 |
| **反应层** | 常驻的 Git 版本化生长行为树，以零 token 成本完成事件路由、上下文装配与条件反射。 |
| **安全层** | 在环境边界强制执行场所权限、主人显式审批、每日预算上限、桌面让渡与密钥/输入隔离。 |

## 核心与扩展包边界

```text
桌面应用  ·  终端 TUI  ·  CLI  ·  MCP / ACP
                     │
         核心运行时与公开 SDK（harness.sdk）
                     │
   ┌─────────────────┼─────────────────┐
   ▼                 ▼                 ▼
Ghost Bot 本体     运行环境包         频道与空间包
（身份、行为树、    （workspace、      （QQ、GitHub、Watch、
 记忆、Commons）    browser、computer） 社区扩展包）
```

- **极简核心**：核心运行时只依赖 Python 3.11+ 标准库与 Agent Space Protocol SDK（`agent-space-protocol`）；重依赖一律留在各自扩展包或独立工作环境中。
- **公开 SDK 边界**：扩展包仅通过 `harness.sdk` 导入 The Harness，可通过 `python tools/check.py <name>` 自动校验。
- **跨前端单一真源**：设置项元数据（全局或身份作用域、中英文标签、控件提示与高级折叠）只声明一次，由桌面应用、终端 TUI 与 CLI 共同消费。

## 常见扩展入口

| 目标 | 推荐方式 | 文档 |
| --- | --- | --- |
| 接入新聊天平台（Telegram、Discord、Slack、飞书等） | 声明式 ASP 频道包 | [编写聊天频道](/docs/zh-cn/extend/channels/) |
| 接入外部工作工具或通知流 | ASP 空间包或 MCP 服务 | [编写扩展包](/docs/zh-cn/extend/packages/) |
| 添加可复用 Agent 能力 | Skill 或 Agent Skill | [编写 Skill](/docs/zh-cn/extend/skills/) |
| 接入新的执行环境 | Embodiment 与 Worker 包 | [添加环境](/docs/zh-cn/extend/environments/) |

如需在五分钟内上手，可直接复制仓库中的 `examples/minimal-package` 或 `examples/minimal-channel` 模板，并运行 `python tools/check.py` 验证。
