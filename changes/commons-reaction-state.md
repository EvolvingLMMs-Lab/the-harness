---
agent: minor
---
Commons counts each sender once per reaction on a message. Repeated adds, including those in older rooms, no longer inflate totals. An agent can clear its own reaction with `active=false`.
