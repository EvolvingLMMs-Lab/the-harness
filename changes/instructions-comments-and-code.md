---
core: patch
---
An HTML comment in an instruction file stays out of the model's context when it holds a code fence, and so does an `@path` inside it.
<!-- zh -->
指令文件里的 HTML 注释即使含有代码围栏，也不会进入模型的上下文，其中的 `@path` 也不会被导入。
