---
core: patch
agent: patch
---
An identity whose `identity.json` is damaged, or may not be read by the user, no longer hides the other identities: `the-harness status` and `the-harness agent list` show every identity, and say for the damaged one which file cannot be read. Commands that name it fail with that message and no traceback.
