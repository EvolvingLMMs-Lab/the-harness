---
core: minor
agent: minor
app: minor
home: minor
---
Make **Agent Space (ASP v0)** a first-class citizen across all four frontends (GUI, TUI, CLI, Python SDK) and ship the built-in persistent **Home Space** (`packages/home/`):

- **ASP v0 Dual-Presence, SSE & Zero-Special-Case Runtime (`packages/agent`)**: Authenticate human actions through a dedicated Owner keypair/presence distinct from the resident agent's presence, preserve full five-state ASP `Outcome` fields (`reason`, `effects`, `known`, `unconfirmed`, `seq`), push live space events via `/api/agent/space_stream` SSE (replacing polling), drive Home Space purely via generic place declarations with zero safety-layer special cases, and fix `spaces.<id>.proactive` for dynamically mounted system spaces.
- **Built-in Home Space (`packages/home/`)**: Auto-mounted ASP v0 space with `--owner`/`--agent` dual admission, Board, sandboxed draft Workbench, Shelf artifacts, `snapshot`/`restore`, `doors`, and a JSON-RPC 2.0 Host Bridge `views` bundle.
- **GUI (`packages/app`)**: Add a first-class **Spaces** section in the sidebar (with a Connect Space dialog for remote `ws://` and packaged spaces), embed the universal Space surface inside the collapsible/expandable Right Split Panel (`panel.js`) with JSON-RPC 2.0 sandboxed iframe Host Bridge, SSE live updates, Structure View, inline ASP `edit`, dynamic vocabulary runner, and full five-state outcome banner.
- **TUI, CLI & Python SDK**: Add full-screen interactive `/spaces` (`/space`, `/home`) browser (`src/harness/tui/spaces.py`) with structure/text/record views, type-filtered vocabulary execution, field editing, connect/disconnect, proactive toggle, and one-key switch to space chat; add `the-harness space` CLI and `Agent.spaces()` / `space_observe/act/edit/record()` SDK methods.

<!-- zh -->
将 **Agent Space（ASP v0）** 升级为全端（GUI、TUI、CLI、Python SDK）一等公民，并内置持久化官方包 **Home Space**（`packages/home/`）：

- **ASP v0 双参与者、实时 SSE 与零特判运行时（`packages/agent`）**：为人类主人引入独立的 Owner 密钥与 presence（与常驻 Agent presence 严格分离），完整透传 ASP 五态 `Outcome`（含 `reason`、`effects`、`known`、`unconfirmed`、`seq`），新增 `/api/agent/space_stream` SSE 实时事件推送替代轮询，以通用声明属性驱动内置空间、彻底消除安全层 `home` 特判，并修复动态挂载空间的 `spaces.<id>.proactive` 配置。
- **内置官方包 Home Space（`packages/home/`）**：启动自动挂载的 ASP v0 空间，支持 `--owner`/`--agent` 双身份准入、白板、沙盒草稿工作台、成果架、`snapshot`/`restore`、`doors` 与标准 JSON-RPC 2.0 Host Bridge `views` 视图包。
- **GUI（`packages/app`）**：在左侧栏新增与项目同构的「空间」区块及「连接空间」弹窗（支持 `ws://` 地址与已安装包空间）；将通用 Space 渲染器原生接入右侧分屏与一键全宽面板（`panel.js`），提供 JSON-RPC 2.0 沙盒 iframe Bridge、SSE 实时更新、Structure View、内联 ASP `edit`、动态词汇执行与完整五态结果条。
- **TUI、CLI 与 Python SDK**：新增全屏交互式 `/spaces`（`/space`、`/home`）视图（`src/harness/tui/spaces.py`），支持 Structure/Text/Record 切换、按实体类型过滤词汇执行、字段编辑、连接/断开、自主权限切换与一键切入空间对话；补齐 `the-harness space` CLI 与 `Agent.spaces()` / `space_observe/act/edit/record()` SDK 接口。
