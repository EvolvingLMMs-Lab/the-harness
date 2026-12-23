---
agent: minor
---
World objects declare what an action left and where (`data["wrote"]`, `data["wrote_in"]`), the world kernel judges from the event records which later events are follow-ups of a write (`world_writes`, `follow_ups`), and `ObjectiveBroadcastField` gains a sixth channel, `follow_up`: the share of an object's writes that got one so far, reported with `set_write_counts`. The App object takes another party's comment or like on a moment as an arrival (`ingest_incoming_moment_comment`, `ingest_incoming_moment_like`). A field state saved earlier still loads.
