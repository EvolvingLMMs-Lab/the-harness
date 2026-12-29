---
agent: patch
---
`the-harness agent adopt SOURCE --id ID` and `the-harness agent import KIND --id ID` give the new identity exactly that id, and refuse one that is taken. Before, a trailing `_` or `-` was dropped, a long id was cut, and a taken id quietly got a number.
<!-- zh -->
`the-harness agent adopt SOURCE --id ID` 和 `the-harness agent import KIND --id ID` 会让新身份使用给定的 id，id 已被占用时会拒绝。以前末尾的 `_` 或 `-` 会被去掉，过长的 id 会被截断，已占用的 id 会被悄悄加上数字。
