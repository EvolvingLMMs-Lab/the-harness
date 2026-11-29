---
core: minor
agent: minor
app: minor
---
Redesigned Settings across the desktop app and terminal chat (`/settings`, `/usage`, `/agent`) from a single backend catalog (`harness.settings.CATALOG_PAGES`): separated Global and Identity scopes with live settings search and a searchable identity switcher (ordered active → recent → name); rebuilt Usage with a top KPI/budget strip, tabbed breakdown, search/sort/hide-deleted filters, Top-10 pagination, and fixed missing model-call `seconds` accounting; unified model auto-save and variant labeling; upgraded New Identity creation in GUI and TUI with model, daily budget, unpriced call cap, autonomous mode, and selectable clone options; and aligned TUI settings/usage with bilingual UI, model picker, and full rules editing.
<!-- zh -->
基于后端单一设置目录（`harness.settings.CATALOG_PAGES`）全面重做桌面端与终端（`/settings`、`/usage`、`/agent`）的设置体系：分离「本机全局」与「身份专属」双区导航，新增设置实时搜索与可搜索身份切换器（按当前 → 最近活跃 → 名称排序）；重做用量页为顶部 KPI 与今日额度条 + Tab 分组明细（支持筛选、排序、隐藏已删、Top-10 分页与点击跳转），并修复 `thoughts.py` / `learning.py` 漏记 `seconds` 导致的 `0.0 秒` 问题；统一模型自动保存语义并区分参数化模型变体；升级桌面端与 TUI 的新建身份流程，支持创建时原子配置默认模型、每日额度、无计费调用上限、自主运行模式及可勾选克隆项；全面对齐 TUI 的中英双语、模型选择器、规则编辑器与用量视图。
