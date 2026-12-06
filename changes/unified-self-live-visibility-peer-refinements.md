---
agent: patch
---

Include in-flight `queued` room handoffs and sanitized landed message `excerpt` (`<=120` chars) on delivered `handoff_status` receipts in private next-turn context; default room-handoff `TaskBoard` staleness to `600s` with explicit `HH:MM` timestamps (`status unknown; last updated HH:MM`); and add pure-integer `room_tasks(this_room=N, other_rooms=M)` counts to the `local_commons`-only self live status pulse.
