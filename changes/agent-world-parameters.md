---
agent: minor
---
The programs of the objects in an agent's world say which arguments they take. `life.world(op="list")` gives them in the form `send(participant, content)` with a line on each argument, `GET /api/agent/world` has them as `parameters`, and an object with programs of its own can say it in its content.
<!-- zh -->
Agent 的世界里，对象的程序会说明自己要什么参数。`life.world(op="list")` 以 `send(participant, content)` 的形式给出，每个参数一行说明；`GET /api/agent/world` 里是 `parameters`；自带程序的对象可以把说明写在自己的内容里。
