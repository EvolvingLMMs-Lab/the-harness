---
agent: patch
---

- Extend Gate 4 negative safety sentinels and solidification prompts to block dispatch leaves from suppressing private-workspace `room.handoff` deliveries or owner-scheduled `calendar.due` alerts (while keeping Plane-2 `context_assembly` `inject` leaves allowed and preserving backward compatibility for pre-existing disabled leaves).
