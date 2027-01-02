---
core: patch
agent: patch
---
Add four generic v2 foundations for real-model autonomous multi-agent evaluation (C2): stateless `CodexSubscriptionBackend` and `StructuredChatModelBackend` adapters (`--ephemeral --sandbox read-only --output-schema` with `ProcessTree` cancellation and neutral protocol prompt), silent `dynamics_flip` transparent context assembly with read-only local `world_overview` (`order=40.0`) and `/Agent` profile support, controlled single-wake multi-step receipt loop (`max_oracle_steps`, default `1` preserving all existing semantics), and `BrowserService` participant-scoped `workspace://` static preview plus optional default public web search (guarded for offline/test fetcher modes), alongside the unscripted C2 runner (`tools/c2_autonomous_eval.py`) and offline contract test suite (`tests/test_c2_real_model_harness.py`).
<!-- zh -->
补齐 C2 真实模型自主运行所需的四块纯通用底座：新增无状态纯函数 `CodexSubscriptionBackend` 与 `StructuredChatModelBackend` 适配器（强制 `--ephemeral --sandbox read-only --output-schema`、`ProcessTree` 取消与中性协议说明），补齐静默 `dynamics_flip` 透明观测与排在 `inject_local_field` 之后的只读 `world_overview`（`order=40.0`）及 `/Agent` 客观档案支持，新增单次唤醒受控多步回执循环（`max_oracle_steps`，默认 `1` 零影响既有行为），在 `BrowserService` 新增严格隔离的 `workspace://` 本地产物预览与离线安全的默认公网搜索补充，并配套无剧本 C2 长跑审计脚本（`tools/c2_autonomous_eval.py`）与离线单元测试（`tests/test_c2_real_model_harness.py`，已登记至 `tools/dev_check.py`）。
