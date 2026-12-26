---
agent: patch
---
A subscription made with `seed_existing: false` is looked at right after it is made, and a changed interval of a subscription holds from then on. Before, both waited until something else happened to the agent.
<!-- zh -->
用 `seed_existing: false` 创建的订阅，创建后马上就会查看它的来源；修改订阅的查看间隔后，也会立即按新间隔执行。以前两者都要等到 Agent 那里发生别的事才生效。
