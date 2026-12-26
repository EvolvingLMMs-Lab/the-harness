---
core: patch
agent: patch
app: patch
external-agents: patch
workspace: patch
---
Reading the state and changes of a folder, or restoring a file in it, no longer runs the hooks, file system monitor or external diff programs its Git repository names.
