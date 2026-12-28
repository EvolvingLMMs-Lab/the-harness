---
core: patch
---
`the-harness run "task" --json` prints the trace to its last record: the records written when the conversation closes after the turn (the `FINISHED` state among them) are no longer left out.
