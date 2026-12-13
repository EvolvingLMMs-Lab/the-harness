---
agent: patch
---
Commons wake prompts and older-event summaries fold repeated reactions by sender, message and token. When the summary reaches its line limit, it keeps room messages ahead of reactions. This leaves stored events and read positions untouched.
