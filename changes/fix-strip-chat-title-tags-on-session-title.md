---
agent: patch
---

Strip `<chat_title>` markup (including nested, unclosed, and truncated tags) and reject refusal strings in `clean_title()`, `fallback_title()`, and `Session._apply_inline_title()`, preventing literal `<chat_title>...</chat_title>` tags from leaking into sidebar chat titles when native ACP backends emit `session_title` updates.
