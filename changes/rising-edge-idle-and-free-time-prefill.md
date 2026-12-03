---
agent: minor
---

Fix `active_idle` to follow a true rising-edge invariant instead of polling on fixed backoff intervals: once an idle or `thought_momentum` wake ends with zero substantive work, latch settled (0 polling, 0 token burn) until real new activity (owner message, direct `@mention`/relevant world event, feed update, or due calendar/intention) occurs, ignore unaddressed shared-room chatter and midnight rollover on the idle latch, and replace the patrol-biased `active_idle` prefill stem with pure endogenous free-time framing.
