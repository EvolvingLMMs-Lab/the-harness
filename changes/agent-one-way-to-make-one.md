---
agent: minor
app: minor
core: minor
---
An agent is made in one way. The first run, **New partner** in the app, `/agent` in the terminal chat, `the-harness agent new` and `Agent.new()` have the same fields (name, look, model, persona, workspace; more: id, 24-hour limit, work directory) and make the same agent, which lives at once when the session host runs. The first run asks for the model first and then for the agent, in the app and in the terminal; an agent of OpenClaw or Hermes can be brought over there instead.

What breaks: no agent called `default` is made by itself any more. Without an agent the app shows only **New partner**, the terminal chat asks for one, and a command says how to make one. Agents you have stay as they are, also one called `default`. `POST /api/agent/identity` has no action `setup`, `/api/agent/presets` gives `fields` and `persona`, and `/api/app/elsewhere` only lists what is there: `POST /api/agent/take` with the action `import` brings it over. The look that an agent without a chosen one gets from its id is another than before, and a picture that an earlier version drew is shown as a picture where its agent had not been opened since.
<!-- zh -->
创建 agent 只有一套流程。首次使用、应用里的“新建伙伴”、终端聊天的 `/agent`、`the-harness agent new` 和 `Agent.new()` 的字段相同（名字、形象、模型、人设、工作区；更多：ID、24 小时上限、工作目录），建出来的 agent 也相同；会话服务在运行时，它建好就开始生活。首次使用在应用和终端里都先选模型，再建 agent；也可以在这一步把 OpenClaw 或 Hermes 的 agent 带过来。

不兼容的变化：不再自动出现一个叫 `default` 的 agent。没有 agent 时，应用只显示“新建伙伴”，终端聊天会先请你建一个，命令会说明怎么建。已有的 agent 不变，叫 `default` 的也不变。`POST /api/agent/identity` 没有 `setup` 动作了；`/api/agent/presets` 给出 `fields` 和 `persona`；`/api/app/elsewhere` 只列出这台电脑上有什么，带过来用 `POST /api/agent/take` 的 `import` 动作。没有选形象的 agent 按 id 得到的样子和以前不同；早期版本画的头像，如果那个 agent 之后没有打开过，会作为一张图片显示。
