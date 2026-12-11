---
name: digest
description: Summarize local Markdown logs, JSON/JSONL records, and RSS/Atom XML feeds into a daily Markdown digest using only Python's standard library.
---

# Daily Digest Skill

Use `build_digest(sources, title=..., date_label=..., max_items=...)` (or `DigestSkill.summarize_digest(...)` when loaded as a package mixin) to turn local log files and RSS/Atom feeds into a concise, deterministic Markdown summary.

Supported inputs:
- Markdown logs (`.md`, `.markdown`): extracts headings and bullet/timestamped entries.
- JSON / JSONL logs (`.json`, `.jsonl`): extracts records from arrays, `{items|entries|events}` wrappers, or newline-delimited objects.
- RSS 2.0 / Atom XML feeds (`.xml`, `.rss`, `.atom`): extracts item titles, timestamps, links, and short summaries.
