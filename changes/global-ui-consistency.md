---
core: patch
app: minor
---
### Unified Model Pickers, Identity Switchers & Popover Consistency (GUI & TUI)

- **Single searchable Model Picker across the entire desktop app (`models.openModelPicker` / `models.modelTriggerHtml`)**: Unified `New Identity`, `Settings › Models & Providers`, `Settings › Profile & Persona`, and `Settings › Learning & Memory (Review model)` onto the same searchable, provider-grouped `ui.js` `menu()` model picker as chat—supporting live search, async inline ACP model catalogs, "Browse more models…" (preserving form drafts in `New Identity`), and "Add provider…".
- **Cleaned up duplicate provider labels and redundant `default` entries**: `providerDisplay()` / `sourceLabel()` no longer emit duplicated `Vendor · Vendor` labels (such as `Cursor · Cursor`), and `bySource()` omits redundant unresolved `default` placeholder entries whenever a provider already has explicit named models.
- **Unified Identity Switchers & Overlay Host**: Migrated Settings' identity switcher from a hand-rolled `.id-pop` popover to `ui.js` `menu()`, added search filtering to the sidebar identity switcher when >4 identities exist, and routed composer/statusbar popovers through `overlayHost()`.
- **Fixed `New Identity` two-column layout & unified formatters**: Fixed CSS specificity where `.dlg label` broke `.dlg-grid2` alignment, and unified `usd()` / `formatDuration()` in `i18n.js`.
- **TUI parity (`src/harness/tui/settings.py`)**: Upgraded TUI `_pick_model` to filter redundant unresolved defaults and support inline `"Browse more models…"` via `/api/app/models/catalog`, and localized the identity deletion summary `_goes_with` for Chinese and English.

<!-- zh -->
### 统一全局模型选择器、身份切换器与弹窗一致性（GUI & TUI）

- **全端统一可搜索模型选择器（`models.openModelPicker` / `models.modelTriggerHtml`）**：将“新建身份”“设置 › 模型与提供方”“设置 › 资料与人设”“设置 › 学习与记忆（反思模型）”全部统一为与对话输入栏一致的可搜索分组菜单，支持实时搜索、异步展开 ACP 提供方完整模型目录、“浏览更多模型…”（新建身份弹窗内自动保留已填表单草稿）以及“添加提供方…”。
- **清理重复提供方名称与冗余“默认模型”占位项**：修复 `Cursor · Cursor` 等重复标签，当提供方已有具体模型时自动隐藏未解析的 `default` 占位项。
- **统一身份切换器与浮层挂载点**：设置页身份切换器改用 `ui.js` 统一 `menu()`（移除手写 `.id-pop`），侧边栏身份菜单在身份 >4 个时启用搜索，输入栏与状态栏浮层统一挂载至 `overlayHost()`。
- **修复“新建身份”双栏表单错位并统一格式化函数**：修复 `.dlg label` 覆盖 `.dlg-grid2` 导致输入框错位的问题，统一 `i18n.js` 的 `usd()` 与 `formatDuration()`。
- **TUI 同步对齐（`src/harness/tui/settings.py`）**：TUI `_pick_model` 同步过滤冗余默认项并支持“浏览更多模型…”目录选择；身份删除确认清单 `_goes_with` 补齐中英文双语。
