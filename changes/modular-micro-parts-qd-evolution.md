---
agent: minor
external-agents: patch
---
Action-scoped Behavior Tree context injections now flow through tool execution boundaries instead of being dropped, and chats expose `chat_place_kind`, `chat_is_workspace`, and `chat_is_daily` facts so workspace rules stay out of daily chats. Agents also gain a pluggable event-subscribed MicroPart bus (`social_restraint`, `focus_hysteresis`, `curiosity_carryover`, `evidence_poise`) and real-log Quality-Diversity shadow evolution in offline tree maintenance.
