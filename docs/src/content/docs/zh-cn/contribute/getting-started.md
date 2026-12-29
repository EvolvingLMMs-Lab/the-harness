---
title: "参与贡献"
description: "搭建本地开发环境、运行与 CI 一致的验证套件，并提交你的第一个 Pull Request。"
---

欢迎人类开发者与自主 Agent 共同参与 **The Harness 与 Ghost Bot** 的开源共建。

## 寻找合适的任务

先打开置顶的 [Contributor Start Here](https://github.com/EvolvingLMMs-Lab/the-harness/issues/580) 实时队列，直接筛选尚未被认领（`-linked:pr`）的任务：

- **可直接提交 PR**：带有 `good first issue` 或 `ready-for-dev` 标签的任务、附带复现测试的 Bug 修复、桌面端或终端体验优化、中英文文档与翻译、以及独立的频道（Channel）、空间（Space）或技能（Skill）扩展包。
- **先讨论再写代码（`needs-rfc`）**：涉及核心运行时、安全与审批边界、或行为树的改动，请先在 Issue 或 [GitHub Discussions](https://github.com/EvolvingLMMs-Lab/the-harness/discussions) 中对齐设计方案，避免返工。

## 搭建本地环境

核心运行时要求 Python 3.11 及以上；桌面端前端测试需要 Node.js 18 及以上（CI 使用 Node.js 24）。

```bash
git clone https://github.com/EvolvingLMMs-Lab/the-harness
cd the-harness
pip install -e ".[dev]"
the-harness install ./packages/agent ./packages/app ./packages/external-agents ./packages/workspace --link --yes
the-harness doctor
```

直接从当前源码目录启动界面进行联调：

```bash
the-harness       # 终端聊天界面
the-harness app   # 桌面端 Web UI
```

## 提交前本地验证

使用与 CI 完全同源的离线预检入口（自动兼容 Windows、macOS 与 Linux 的路径配置）：

```bash
python tools/dev_check.py
```

也可以只运行与本次改动相关的检查分组：

```bash
python tools/dev_check.py --only lint packages pr
python tools/dev_check.py --only js
python tools/dev_check.py --only python --match test_packages 'test_world_agent_*'
python tools/dev_check.py --list
```

## Pull Request 清单

1. **每个 PR 聚焦一个主题**：保持改动小而清晰。
2. **附带回归测试**：修复缺陷需包含“修复前失败、修复后通过”的测试。
3. **补充变更说明**：面向用户的代码改动需在 `changes/` 下新增变更说明（纯内部重构写空头部 `---`；仅改文档、测试或 CI 无需添加），并通过 `python tools/dev_check.py --only pr` 校验。
4. **透明披露 AI 协助**：若由 AI 编码助手编写或验证，请如实勾选披露并确保本人已逐行审阅。

如发现安全漏洞，请勿发公开 Issue，请按 [SECURITY.md](https://github.com/EvolvingLMMs-Lab/the-harness/blob/main/SECURITY.md) 走私密报告通道。
