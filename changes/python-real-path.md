---
core: patch
agent: patch
app: patch
browser: patch
computer: patch
eval: patch
external-agents: patch
feishu: patch
local-models: patch
---
On Windows, the session host and every Python process The Harness starts open Python's own files in their real folder. In an environment made by uv they went through a directory link, which on some versions of Windows used up the computer's memory over days.
