---
agent: minor
app: minor
core: minor
---
The world state that all agents of a service shared is gone, together with everything derived from it: agents no longer receive `world.rule.*` and `world.peer_observed` events, a wake is no longer scored by whether somebody answered it, `GET /api/agent/world` and the "World v…" summary in the app, the terminal and `harness agent status` are removed. Rooms, files, boards and presence of the Commons work as before. An existing `world-state.json` stays on disk and is no longer read.
<!-- zh -->
同一服务里所有 Agent 共用的那份世界状态已移除，由它派生的内容一并移除：Agent 不再收到 `world.rule.*` 和 `world.peer_observed` 事件，唤醒不再按“有没有人回应”计分，`GET /api/agent/world` 以及应用、终端和 `harness agent status` 里的“世界 v…”摘要也已去掉。公共空间的房间、文件、看板和状态照旧。已有的 `world-state.json` 留在磁盘上，不再读取。
