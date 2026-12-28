---
core: patch
---
`the-harness install --project` and `the-harness remove --project` keep `harness.toml` readable when its `[packages]` line ends in a comment. They wrote a second `[packages]` table before, and the next command stopped on the file.
<!-- zh -->
`harness.toml` 里 `[packages]` 一行末尾带注释时，`the-harness install --project` 和 `the-harness remove --project` 写出的文件仍然可以读取。此前它们会再写一个 `[packages]` 表，下一条命令就在这个文件上停下。
