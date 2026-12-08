---
agent: patch
external-agents: patch
---
Tear down failed ACP conversation runners immediately instead of lingering until the 5-minute idle-hibernation timeout, ensure `Session._ensure_run()` closes and joins any still-alive `ERROR`/`FINISHED` runner thread before spawning a replacement, and classify ACP protocol/transport failures as privacy-safe recoverable `acp_error` in `decision-trace.jsonl`.
<!-- zh -->
ACP 对话线程在单轮异常置为 `ERROR` 后立即退出主循环并执行 `_teardown(close_remote=True)` 释放受损专用 peer，不再滞留至 5 分钟休眠超时；`Session._ensure_run()` 在拉起新 run 前统一关闭并 `join` 仍在存活的旧线程（含 `ERROR`/`FINISHED` 态）；`classify_error_kind()` 新增隐私安全、可恢复的 `acp_error` 分类。
