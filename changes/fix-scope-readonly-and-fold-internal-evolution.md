---
core: patch
agent: patch
app: patch
---
Fixed L4 scope inspection misclassifying read-only shell commands (`powershell` `Get-ChildItem`, `cmd /c dir`, AST-verified read-only `python -c`, `echo`/`ls` pipelines) as cross-place writes, simplified L4 write-locality refusal text, and folded internal self-evolution records (`learned`, `tree_evolve`, `remember`, `intend`, `norm`) into compact collapsible background rows across GUI and TUI instead of exposing raw JSON above replies.
<!-- zh -->
修复了主对话向下只读探测目录时常见只读命令（`powershell` `Get-ChildItem`、`cmd /c dir`、只读 `python -c`、`echo`/`ls` 管道等）被 L4 写边界误拦的问题并精简报错文案；同时在桌面端与 TUI 中将内部自演化记录（`learned`、`tree_evolve`、`remember`、`intend`、`norm` 等）默认收进可展开折叠行，不再裸露大段 JSON 在回复上方。
