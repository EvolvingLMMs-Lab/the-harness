---
agent: minor
app: minor
---
- Bind each agent's main conversation to a dedicated personal workspace folder (`<identity>/workspace/` by default, strictly isolated from internal state and omitted from the sidebar Projects list), with configurable directory (`agent.workspace_path`) and L4-enforced disk quota (`agent.workspace_quota_mb`, default 1024 MB; reads and deletes stay allowed when full) in the Create Agent wizard and identity settings.
- Fix main-chat and native ACP (`native_agent=True`) static system prompt framing to state objective conversation topology (main private conversation with owner + personal workspace path/quota, with zero domain priors) and stop tagging first-start `world.ready` wakes as `reflex_miss`.

---
- 为每个智能体的主对话绑定专属个人空间目录（默认位于 `<identity>/workspace/`，与内部运行状态严格隔离，且不污染左侧项目列表），支持在新建向导和身份设置中自定义目录（`agent.workspace_path`）与 L4 磁盘空间上限（`agent.workspace_quota_mb`，默认 1024 MB，超限时拦截写入但始终允许读取与删除清理）。
- 修复主对话及原生 ACP 智能体（`native_agent=True`）的静态系统提示词拓扑声明（明确当前是与主人的主私密对话及个人空间路径与配额，保持零领域先验），并不再将首次启动的 `world.ready` 标记为 `reflex_miss`。
