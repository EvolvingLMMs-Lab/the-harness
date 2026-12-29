---
core: patch
---
An MCP server given two variables or headers that differ only by case or punctuation (`QA` and `qa`, `X-QA` and `X_QA`) is refused instead of giving both the value of the last.
