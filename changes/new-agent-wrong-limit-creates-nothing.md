---
agent: patch
---
A request to create an agent with a 24-hour limit that cannot be set (`/api/agent/identity`, for example `"limit": 0`) creates nothing. Before, it answered with the error and created the agent without a limit, so the same request with a valid limit was refused because the agent existed already.
<!-- zh -->
新建 Agent 的请求（`/api/agent/identity`）带了无法设置的 24 小时上限（例如 `"limit": 0`）时，不再创建任何东西。以前它一边返回错误，一边仍然创建了一个没有上限的 Agent，于是换成有效上限重试时又因为 Agent 已存在而被拒绝。
