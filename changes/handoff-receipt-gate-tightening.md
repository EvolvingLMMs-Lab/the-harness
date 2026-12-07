---
app: patch
---

Require `status: "queued_for_room_seat"` before rendering a room-seat handoff receipt card so non-handoff action results carrying `action_id` and `delivery_status: "queued"` keep their normal output, and lock out-of-order `handoff_status` sequence selection and same-room receipt matching with frontend regression tests.
<!-- zh -->
收紧私聊交办回执卡的匹配条件，仅在 `status === "queued_for_room_seat"` 时替换为回执卡，避免同时带 `action_id` 与 `delivery_status: "queued"` 的非交办输出被误判；同时补齐乱序 `handoff_status` 序号选取与同房 `receipt.room` 判定的前端回归用例。
