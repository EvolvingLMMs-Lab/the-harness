---
agent: minor
---
Multi-chat workspace execution now follows a unified scope hierarchy (`identity` > `place:<id>` > `thread:<id>`, with external shared chats isolated): read visibility penetrates strictly downward, write ownership stays local to each scope's workspace (L4 refuses cross-place direct writes and guides delegation via `life.intend(place=...)` or `life.calendar(place=...)`), user-started `new` threads remain strictly reactive-only, mid-turn folder self-echoes are suppressed in real time, and child private scopes gain an optional `life.note_parent(text=...)` primitive for agent-judged upward updates.
<!-- zh -->
多对话与多工作区执行现采用统一的作用域层级规范（`identity` > `place:<id>` > `thread:<id>`，外部共享群聊严格隔离）：只读视野沿层级单向向下穿透，写权限严格局部归属于各作用域自身工作区（L4 拦截跨项目越界直写并引导通过 `life.intend(place=...)` / `life.calendar(place=...)` 委托给对应项目常驻窗口），用户新建对话（`new`）严格被动不自发后台运行，回合进行中的目录写入实时抑制自回声，并向子作用域提供由 Agent 自主决定是否调用的 `life.note_parent(text=...)` 向上同步原语。
