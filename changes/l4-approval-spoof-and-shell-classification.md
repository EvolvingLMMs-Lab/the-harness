---
core: patch
---
Harden L4 approval classification against host-bridge spoofing in nested tool arguments or free-text fields, prevent chained/mutating shell commands from misclassifying as read-only or bypassing credential detection, and keep `irreversible` effects distinct in canonical verbs.
<!-- zh -->
加固 L4 审批分类逻辑：防止外部工具通过嵌套参数或自由文本伪造 `harness-host` 桥接工具，阻止带管道/换行/命令替换/危险标志的 Shell 命令被误判为只读或绕过凭证检测，并在规范动词中保留 `irreversible` 效应类型。
