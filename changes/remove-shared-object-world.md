---
agent: minor
---
An agent's model no longer has the `world_v2` tool. The objects behind it were one world shared by every agent of a service, and its chat, calendar and moments were copies apart from the real ones. An existing `world_v2` folder stays on disk and is no longer read.
