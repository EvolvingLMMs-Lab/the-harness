---
core: patch
---
In the terminal chat of an identity, `/effort default` and the menu item "The model's default" set the model's own default effort for the conversation, as the app and `Agent.choose_model(effort="default")` do. Before, they cleared the choice, and the conversation took the identity's effort.
<!-- zh -->
在身份的终端对话里，`/effort default` 和菜单项“The model's default”会把这次对话的思考强度设为模型自己的默认值，和应用以及 `Agent.choose_model(effort="default")` 一致。以前它们会清掉选择，对话改用身份设置的强度。
