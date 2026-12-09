---
agent: patch
---
Fixed `Calendar.summary()` crashing with `KeyError: 'code'` whenever any approval request is pending (rows now use `id` / optional `channel_code`), and fixed multi-day summary spending omitting intermediate calendar days.
