---
core: patch
workspace: minor
agent: patch
app: patch
---
Project workspaces now run in-process without a 4-chat worker cap, idle resident conversations are evicted cleanly when capped environment pools fill up, startup timeouts clean up waiting threads, and benign client-disconnect tracebacks are silenced in HTTP logs.
<!-- zh -->
项目工作区改为进程内轻量化运行且默认不再受 4 个并发上限限制，受限环境池满载时可正常回收空闲常驻对话，启动超时会及时清理等待线程，并过滤 HTTP 服务中无害的客户端断连异常日志。
