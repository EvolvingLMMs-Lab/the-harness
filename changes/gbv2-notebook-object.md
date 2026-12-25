---
agent: minor
---
Add the notebook world object, the agent itself as the fourth thing of the world: each agent leaves, reads, lists and removes its own notes, which no other agent can see. Leaving a note declares the note as left and its references as used, and reading one declares it as used. Notes are kept one file per agent in the system's data directory.
