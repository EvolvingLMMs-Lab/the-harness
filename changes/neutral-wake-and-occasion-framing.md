---
agent: minor
---
Autonomous wake turns now emit neutral factual `[YYYY-MM-DD HH:MM | wake] [Wake: ...]` cues instead of scripted first-person `<inner_thought>` monologues or implicit assistant prefills, and per-turn `Capabilities:` headers and room context framing now describe occasions (`setting=shared_room`, `setting=project_workspace`, `setting=personal_space`) instead of body-part metaphors (`mouth-only` / `full-hands`) while keeping all L4 capability invariants intact.
<!-- zh -->
自主唤醒回合现使用中立客观的 `[YYYY-MM-DD HH:MM | wake] [Wake: ...]` 事实提示，不再注入脚本化的第一人称 `<inner_thought>` 独白或隐式助手预填；同时每回合 `Capabilities:` 头与房间上下文 framing 改为基于场合的描述（`setting=shared_room`、`setting=project_workspace`、`setting=personal_space`），移除 `mouth-only` / `full-hands` 身体部位隐喻并完整保留所有 L4 能力边界不变量。
