---
agent: patch
---
Detect owner-authored room/channel messages across `preview_evolve`, `replay_check`, `PolicyCompiler.distill()`, and wake traces; surface `op="preview"` (`preview_op`, `window_hours`) consistently across `tree_evolve` schemas and guides; add per-file locking, strict boolean parsing, atomic append metadata, and optimistic CAS (`expected_sha`) to Commons `write_file`; and advance the room cursor on stale `commons.send` and `commons.read` to eliminate redundant double-wakes.
<!-- zh -->
在 `preview_evolve`、`replay_check`、`PolicyCompiler.distill()` 与唤醒轨迹中统一识别共享房间/频道内的主人消息；在所有后端的 `tree_evolve` 工具声明与提示中补齐 `op="preview"`（`preview_op`、`window_hours`）；为 Commons `write_file` 增加按文件锁、严格布尔解析、原子追加元数据及乐观锁（`expected_sha`）；并在 `commons.send` 过期检查与 `commons.read` 返回已读消息时推进房间游标，避免重复二次唤醒。
