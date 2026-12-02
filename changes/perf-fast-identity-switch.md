---
core: patch
agent: patch
app: patch
---
Speed up agent identity switching in the desktop app and backend: cache package `settings.toml` schema discovery in `harness.settings.SCHEMA` until `packages_changed()` or environment change (eliminating thousands of repeated `stat()` syscalls per `Agent.list()`), switch `Identity.workspace_usage_bytes()` to a 30s TTL with non-blocking stale-while-revalidate refresh, and remove the serial waterfall and duplicate `/api/agent/identities` fetches in `useIdentity()` so the chat view switches immediately in parallel with sidebar refresh while `slow()` updates in the background.
<!-- zh -->
大幅加速桌面端与后端切换 Agent 身份的响应速度：在 `harness.settings.SCHEMA` 中按包缓存键复用 `settings.toml` 发现结果（仅在 `packages_changed()` 或环境变化时失效，消除 `Agent.list()` 中数千次重复 `stat()` 调用），将 `Identity.workspace_usage_bytes()` 改为 30 秒 TTL + 过期后后台异步刷新（stale-while-revalidate），并在前端 `useIdentity()` 中消除串行瀑布流与重复的 `/api/agent/identities` 请求，使主对话视图与侧边栏列表并行立即切换、`slow()` 放到后台异步刷新。
