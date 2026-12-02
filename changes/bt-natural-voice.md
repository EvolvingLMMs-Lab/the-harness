---
agent: minor
---
- Move conversational voice hygiene into a soft, evolvable Behavior Tree `inject` seed node (`natural_voice`) on the `agent/ghost-bot` branch (keeping `t_min` minimal and removing hardcoded expression rules from `Session._system_prompt()`), unifying API, native-tools, and ACP backends without duplicate injection.
- Trim internal scope-path jargon from main-chat topology framing and L4 write-locality refusal messages.

---
- 将自然表达与不泄露内部机制的规则收归为 `agent/ghost-bot` 分支上的可演化行为树 `soft` `inject` 种子节点（`natural_voice`，保持 `t_min` 纯净，同时移除静态系统提示词里分裂的硬编码表达规则），统一覆盖 API / Native Tools / ACP 后端且避免重复注入。
- 精简主对话拓扑说明和 L4 写范围拦截提示里的内部作用域路径黑话。
