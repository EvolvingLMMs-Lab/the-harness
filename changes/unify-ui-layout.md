---
app: patch
---
Unify shell layout geometry from first principles so the primary left rail (main sidebar and Settings nav), top bars, and elevated rounded workspace stages share a single set of CSS tokens, rules, and resize state (`--w-side` / `layout.side`), eliminating width jumps and horizontal Back-button drift when switching into Settings.
<!-- zh -->
从第一性自下而上统一桌面端壳层布局几何：在 `tokens.css` 与 `app.css` 中收拢共享的左侧主轨、顶栏高度与圆角主舞台原语，主侧边栏与设置页左栏彻底共用同一套 `--w-side` / `layout.side` 宽度与拖拽状态，移除独立的 `--w-settings` 及设置页返回按钮的水平 `transform` 补丁，并清理重复的日历/面板边距规则。
