---
agent: minor
app: minor
core: minor
---

### English
- **Default-on startup & auto-resume**:
  - `agent.autostart` ("Keep working after a restart") now defaults to `true` across settings, the Windows NSIS installer, the Tauri desktop shell (one-time first-launch marker so explicit user opt-outs are always respected), GUI onboarding, and TUI onboarding.
  - Added global setting `agent.auto_resume` ("Resume interrupted work on startup", default `true`) in Settings › General, TUI `/settings`, and CLI `the-harness config`. When the app or session host restarts after a graceful quit, update restart, or unexpected reboot, `Life` automatically resumes interrupted turns from their saved checkpoint (with a 2-attempt crash-loop cap, while never auto-resuming manually stopped, paused, held, or user-superseded chats).

### 中文
- **开机自启与启动自动恢复默认开启**：
  - `agent.autostart`（「开机后继续工作」）在设置项、Windows 安装向导、Tauri 桌面壳（一次性首次默认标记，始终尊重用户手动关闭的选择）、GUI 与 TUI 首次引导中均改为默认开启。
  - 新增全局设置项 `agent.auto_resume`（「启动时自动恢复未完成工作」，默认开启），在设置 › 通用、TUI `/settings` 与 CLI `the-harness config` 同步呈现。应用重启、更新重启或异常断电重启后，`Life` 自动从已保存的断点续跑上次被中断的工作（带连续 2 次防崩溃循环上限，且不会自动恢复用户手动停止、暂停或已排队新指令的对话）。
