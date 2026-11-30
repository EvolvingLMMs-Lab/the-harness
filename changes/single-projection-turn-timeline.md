---
app: patch
---

Replace HTML regex heuristics in `thread.js` with a single pure feed projection (`deriveFeedModel` / `renderFeed`) implementing the T3 Code / Codex single-active-row model so the transcript never renders two concurrent `Working` spinners between tool steps.

---

将 `thread.js` 中的 HTML 正则猜测替换为统一的纯数据投影层（`deriveFeedModel` / `renderFeed`），按 T3 Code / Codex 单一活跃行模型由活动组头部独占唯一转圈指示器，彻底消除工具间隙出现两个 `工作中` 同时转圈的问题。
