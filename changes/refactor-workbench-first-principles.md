---
core: patch
agent: patch
app: patch
---

First-principles workbench architecture overhaul across Desktop App, Backend, and Terminal TUI:

- **Desktop Root Shell & Design System**: Replaced fixed `.pg-win` overlay caption buttons with a dedicated 32px Row-1 `.pg-titlebar` (brand, File/View/Window menus, drag region, native 46x32 caption controls on Windows/Linux, 78px traffic-light inset on macOS, 0px in web mode), eliminating all titlebar collisions across Chat, Overview, Calendar, Customizations, and Settings. Consolidated unified radii and monotonic Z-index tokens (`--z-base` through `--z-toast`).
- **Workbench Spatial Model**: Added unified 40px full-width Chat breadcrumb header (`Project / Title`), redesigned Overview as an Antigravity-style inset rounded card (no competing topbar, no redundant workspace KV table, up to 20 PRs with `See all`, collapsible Tasks/Goals/Artifacts), added a compact Diff Summary Bar above the composer (`N files changed +A -D`), moved Terminal into a full-width bottom resizable drawer (`Ctrl+\``), and kept Review/Files/Artifact/Browser in a right resizable split work pane.
- **Desktop Surfaces**: Single-line 30px sidebar rows with navigation history (`Alt+Left/Right`), pinned project chats kept inside their project, clickable `@scope:ref` mention pills inside user bubbles, single 24px composer footer row, responsive Calendar view selector (`< 720px`), and 6-tab Customizations with dedicated Memory CRUD, zero search-input focus loss, and real settings wiring.
- **Backend & SSH Parity**: Unified local and SSH workspace handling in `overview()` and `place_search()`, increased PR limit to 20, included diff line counts (`diff_added`/`diff_removed`), and added SSE-priority busy state guard against stale polling bounce.
- **Terminal TUI Parity**: Aligned `Shift+Tab` and `/mode` (`/plan`, `/ask`, `/auto`, `/full`) with 4-level execution modes, upgraded approvals to 3 options forwarding `scope="session"`, added structured `@rule:/@memory:/@chat:/@artifact:/@file:/@skill:` completion, added `/artifacts`, `/rewind`, and Agent `/diff`, rendered `artifact` and `task_step` events, wired real `/api/agent/attach` uploads, and synced auto-generated titles live into the status bar.
<!-- zh -->
从第一性原理重构桌面端、后端与终端 TUI 工作台架构：

- **桌面端根壳与设计系统**：用独立 32px 顶栏 `.pg-titlebar`（品牌、File/View/Window 菜单、拖拽区及各平台原生窗口按钮）替换固定悬浮 `.pg-win`，消除 Chat、Overview、Calendar、Customizations 与 Settings 的顶栏遮挡，并统一圆角与单调 Z-index 体系。
- **工作台空间模型**：新增 40px 全宽对话面包屑头，将 Overview 重构为嵌入式圆角卡片（最多展示 20 个 PR、可折叠 Tasks/Goals/Artifacts），在输入框上方新增 Diff 摘要条，将终端移至底部可调全宽抽屉（`Ctrl+\``），并将 Review/Files/Artifact/Browser 收归右侧可调分栏工作区。
- **桌面端交互面**：侧边栏单行 30px 列表与前进/后退导航（`Alt+Left/Right`）、置顶项目对话保留在项目内、用户气泡中可点击 `@scope:ref` 标签、24px 单行输入底栏、响应式日历视图，以及 6 标签页 Customizations（含独立 Memory 增删改查、不丢搜索焦点）。
- **后端与 SSH 一致性**：统一本地与 SSH 工作区的 `overview()` 和 `place_search()`，PR 上限提至 20，补齐 diff 增删行数，并以 SSE 优先防轮询状态抖动。
- **终端 TUI 对齐**：`Shift+Tab` 与 `/mode` 对齐 4 级执行模式，审批升级为 3 选项并透传 `scope="session"`，新增结构化 `@` 补全与 `/artifacts`、`/rewind`、`/diff`，渲染 `artifact` 和 `task_step` 事件，接入真实附件上传并实时同步自动生成的对话标题到状态栏。
