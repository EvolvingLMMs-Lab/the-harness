---
core: patch
---
A command run with another `HARNESS_HOME` no longer uses the session host that was started with the previous one, which wrote to the identity of the same ID there. An idle host of another home is replaced; one with open sessions takes no new work and says which home it was started with.
