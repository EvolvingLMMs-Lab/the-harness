---
agent: minor
---
World objects declare what an action left, where, and which existing things it used (`data["wrote"]`, `data["wrote_in"]`, `data["used"]`), the world kernel judges from the event records which later records are follow-ups of a write (`world_writes`, `follow_ups`), and `ObjectiveBroadcastField` gains a sixth channel, `follow_up`: the share of an object's writes that got one so far, reported with `set_write_counts`. The field's saved state has a new schema, `objective-broadcast-v2`; a state saved as `objective-broadcast-v1` still loads. The Terminal object now diffs every authorized root, so a command's `file_diff` also lists files it wrote outside its working directory's root, and a background process that ends on its own cites the event that started it.
