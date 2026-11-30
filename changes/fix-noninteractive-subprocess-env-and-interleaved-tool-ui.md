---
core: patch
agent: patch
external-agents: patch
workspace: patch
app: patch
---

Prevent headless Git, Git Credential Manager, and pager interactive hangs via shared `noninteractive_environment()` defaults (`GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never`, `GIT_PAGER=cat`, `PAGER=cat`, `GH_PAGER=cat`, `SSH_ASKPASS_REQUIRE=never`) across ACP peers, workspace commands, and place checks, while surfacing active in-flight tool calls cleanly below mid-turn commentary prose in both the desktop app (`commentary_tool` phase) and terminal chat.

<!-- zh -->

通过统一的 `noninteractive_environment()`（默认注入 `GIT_TERMINAL_PROMPT=0`、`GCM_INTERACTIVE=never`、`GIT_PAGER=cat`、`PAGER=cat`、`GH_PAGER=cat`、`SSH_ASKPASS_REQUIRE=never`）防止外部 ACP 代理、工作区命令与项目后台检查因无头 Git / 凭据管理器 / 分页器交互提示而无限卡死；同时在桌面端（新增 `commentary_tool` 阶段）与终端 TUI 中将同轮中间说明文案之后发起的活跃工具调用以单转圈与实时计时清晰展示。
