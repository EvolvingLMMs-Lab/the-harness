---
agent: minor
app: minor
---

Fix Commons ASP verb result wrapping (`list_files`, `read_file`, etc.), enforce explicit `content` on `write_file`, allow agents to delete their own shared files in shared rooms, and add full `@mention` support (targeted `addressed` routing, composer `@` autocomplete, clickable rail members, and mention highlight pills).
<!-- zh -->
修复公共空间 ASP 动词返回值漏包 `result` 导致读目录/读文件无回传的问题，`write_file` 缺 `content` 时直接报错拒绝静默建空文件，放开共享房间内删除自己创建的共享文件，并新增完整的 `@` 提及能力（精准 `addressed` 路由、输入框 `@` 自动补全、点击成员快速 `@` 与消息内 `@` 高亮标签）。
