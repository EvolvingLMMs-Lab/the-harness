---
agent: patch
---
A chat whose `meta.json` is missing is now recovered with its inferred kind instead of always being labelled as a legacy read-only conversation: the main conversation stays the main conversation (and stays writable) when its metadata file is lost, and a chat that has records recovers as a normal chat. A legacy conversation with no records is still read-only.
