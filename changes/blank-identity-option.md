---
core: patch
agent: patch
---
An empty `--identity` (for example from a variable a script left unset) is refused by every command that takes it, instead of acting on the current identity.
