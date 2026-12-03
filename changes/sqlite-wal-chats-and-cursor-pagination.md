---
agent: minor
app: minor
---
Move resident chat transcript storage to a per-identity SQLite WAL database (`sessions/chats.db`, indexed on `(chat, seq)`) with automatic one-time streaming migration from legacy `events.jsonl` and consistent `sqlite3` backup snapshots; stop storing full multi-MB `messages` prompt arrays inside `model_request` chat records; add standard `before`/`after`/`limit`/`has_more` cursor pagination to `/api/agent/chat` with suffix-preserving prepend and scroll anchoring in the desktop UI; make `/api/agent/stream` event-driven per chat (keepalive-only on idle timeout with zero disk reads); and abort stale identity fetches with `AbortController` on Ghost Bot switches.
<!-- zh -->
将常驻 Agent 对话记录迁至按 `(chat, seq)` 建索引的 SQLite WAL 存储（`sessions/chats.db`），首次读取自动流式迁移旧 `events.jsonl` 并通过 `sqlite3` 备份 API 保证 WAL 备份一致性；不再把数 MB 的完整 `messages` 历史写入 `model_request` 对话记录；为 `/api/agent/chat` 与桌面端对话流新增标准的 `before`/`after`/`limit`/`has_more` 双向游标分页、向上滚动懒加载与视口锚定；将 `/api/agent/stream` 改为按会话事件驱动推送（空闲超时只发心跳、零读盘），并在切换 Ghost Bot 时通过 `AbortController` 中止旧身份在途请求。
