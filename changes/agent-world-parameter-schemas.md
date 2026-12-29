---
agent: minor
---
Each argument that a program in an agent's world takes comes with a JSON Schema, as `schema` next to `about` in `GET /api/agent/world`: whether it is text, a number, true or false, a time, one of a few values, a participant, or an object. What an MCP server or a channel says of its tools is handed on as it is.

A node of the behavior tree that calls a program is refused when it is added or changed if the arguments are not what that program takes, and the answer names the one that is wrong. Until now it was kept, and failed when the call was made.
<!-- zh -->
Agent 的世界里，程序的每个参数都带一份 JSON Schema，在 `GET /api/agent/world` 里是 `about` 旁边的 `schema`：文字、数字、是/否、时间、几选一、参与者，还是对象。MCP 服务器和渠道自己给出的写法原样转出。

增加或修改行为树的节点时，要调用的程序不收这样的参数，就当场拒绝，并说明是哪一个参数不对。以前会照样存下，到调用时才失败。
