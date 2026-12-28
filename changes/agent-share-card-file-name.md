---
agent: patch
---
`the-harness agent share ID --card --to FILE` refuses a file that is not named `.png` or `.json`. Before, it wrote a JSON card under any other name, which `the-harness agent adopt` then did not read as a card.
<!-- zh -->
`the-harness agent share ID --card --to FILE` 只接受 `.png` 或 `.json` 的文件名。以前别的文件名也会写出一张 JSON 卡片，而 `the-harness agent adopt` 不把它当作卡片读。
