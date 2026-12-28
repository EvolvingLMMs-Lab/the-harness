---
agent: patch
---
A new agent that is not created, for example because its ID exists already, no longer changes what the next new agent suggests under "What to call you". Before, the name given with the refused request (New Agent in the app, `the-harness agent new --owner-name`) was saved all the same.
<!-- zh -->
新建 Agent 没有成功时（例如 ID 已存在），不再改动下次新建时“怎么称呼你”里默认填入的名字。以前被拒绝的请求里填的名字（应用里的“新建 Agent”，或 `the-harness agent new --owner-name`）照样会被保存。
