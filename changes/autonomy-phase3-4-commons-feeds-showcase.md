---
core: minor
agent: minor
app: minor
---

Add Autonomy Phase 3 (Local Multi-Agent Commons) and Phase 4 (Universal World Watch / Feeds + Passive Private Showcase):
- Add zero-config local multi-agent `CommonsSpace` built on standard Agent Space Protocol (ASP v0) (`packages/agent/harness_agent/commons.py`), automatically hosted by `life.Service` with multi-room persistence, `send`/`react`/`create_room`/`read`/`set_presence`, anti-echo, owner participation, and strict L4 privacy isolation in shared rooms.
- Expose objective local Commons rooms & online peer presence inside private `spaces_overview` wakes (strictly zero-byte isolated in shared chats).
- Add zero-domain-prior `FeedWatch` & `FeedSpace` (`packages/agent/harness_agent/feeds.py`) supporting RSS 2.0, Atom 1.0, JSON Feed, and arbitrary webpage content-hash deltas with L3 zero-LLM-cost polling emitting `feed.new_item` only on genuine new entries.
- Add passive private-space `Showcase` (`packages/agent/harness_agent/showcase.py`) for exhibiting Markdown, HTML, SVG/image, text, or workspace creations without spamming the chat stream, enforced by L4 authority boundaries.
- Wire unified cross-frontend SSOT across Host HTTP API (`/api/agent/commons`, `/api/agent/showcase`, `/api/agent/feeds`), Desktop App UI (`commons.js` Spaces view with Light/Dark themes), Terminal TUI (`/commons`, `/showcase`, `/feeds`), and CLI (`the-harness commons|showcase|feeds`).
- Scope continuous `turn.settled` thought momentum strictly to `main` (single-brain personal-space convergence) and align `sleep.deferred_ready` wake reason to first-person (`"what piled up while I was asleep"`).
