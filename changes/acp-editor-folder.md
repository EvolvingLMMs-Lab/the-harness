---
acp: patch
---
A thread started from an editor through `the-harness acp` works in the folder the editor opened it in: a project is bound to that folder, and with the default `session.environment = "ask"` the thread works as a project there instead of failing on its first prompt.
<!-- zh -->
编辑器通过 `the-harness acp` 开的线程现在在编辑器打开它的文件夹里工作：项目绑定到这个文件夹；`session.environment` 为默认的 `ask` 时，线程按项目在该文件夹工作，不再在第一次 prompt 时失败。
