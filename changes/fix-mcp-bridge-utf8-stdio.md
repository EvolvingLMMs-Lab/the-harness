---
external-agents: patch
---
Force explicit UTF-8 binary stdio framing in the host-tools MCP bridge so non-ASCII and CJK tool arguments and outputs no longer fail with surrogate or codepage encoding errors on Windows.
<!-- zh -->
宿主工具 MCP stdio 桥接改为显式 UTF-8 二进制读写，修复 Windows 默认代码页下传入或返回中文等非 ASCII 内容触发 UTF-8 surrogate 报错的问题。
