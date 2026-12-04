---
core: patch
agent: patch
external-agents: patch
---
Enforce strict shared-room isolation across both TaskRun/API and ACP backends, gate all prompt tool guidance by actually mounted tools, clarify upfront window identity (`window=shared_room (..., mouth-only)` vs `window=private_1to1 / private_project (..., full-hands)`) in the `Capabilities:` header, and add L4-safe provenance-tagged room-to-personal handoff via add-only `life__intend` (forced `incubating` `thread` in `main`, untrusted peer provenance, zero auto-wake or folder targeting).

<!-- zh -->
在 TaskRun/API 与 ACP 双后端统一收紧共享房间隔离（移除本地命令/脚本与工作区工具面），所有提示词工具说明严格按当前实际挂载工具动态生成，在每轮 `Capabilities:` 头部明确前置窗口身份（共享房间 `mouth-only` vs 私人 1:1 / 项目窗口 `full-hands`）与实际可用工具边界，并开放受 L4 约束、带来源标记的房间到个人空间交接口（仅允许 `life__intend(op="add")` 入队为 `main` 的 `incubating` `thread`，标注 `untrusted_source` 与 `authority="peer"`，不自动唤醒、不提权）。
