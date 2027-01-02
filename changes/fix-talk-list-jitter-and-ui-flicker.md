---
core: patch
app: patch
---

Fix left Messages thread list jumping/reordering on background agent heartbeats and stop avatar DOM flickering on refresh:

- Filter `LegacyChatsDbAdapter._sync_partner_db` to compute `updated_ts` strictly from user-visible chat events (`event IN ('user', 'reply')`) and `talk_messages`, self-healing previously inflated `updated_ts` values so background `woken` / `reaction` / `task_step` ticks never bump idle DM threads to the top with "刚刚".
- Guard `syncOwnerAvatars()` in `talk.js` so unchanged owner avatars are not rewritten via `innerHTML` on every refresh, remove the redundant premature `drawList()` inside `sync()`, and preserve unchanged `.tk-pic` avatar DOM nodes when updating thread rows.
