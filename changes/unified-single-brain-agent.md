---
core: minor
agent: minor
app: minor
---
Unify the resident agent onto a single-brain `TaskRun` lifecycle per chat with lazy kernel startup, host-owned `life.*` tools, silent `<done>` wake completion, idle hibernation, and live mid-turn steering (`/api/agent/steer` and `/steer` in the terminal) across the app, TUI, CLI, and SDK.
<!-- zh -->
将常驻 Agent 统一到每个对话一套单大脑 `TaskRun` 生命周期：支持按需懒启动 Kernel、宿主安全边界内 `life.*` 工具、自主唤醒静默 `<done>` 结束、空闲休眠恢复，以及 App/TUI/CLI/SDK 全端一致的回合中实时插话（`/api/agent/steer` 与终端 `/steer`）。
