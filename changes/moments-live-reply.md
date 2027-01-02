---
core: patch
agent: minor
---

- Connect Platform Moments (`/api/moments/*`) posts and comments to resident Agent `Life` instances via `MomentsReplyBridge`, enabling local partners to automatically comment on owner Moments and reply to follow-up comments while preventing agent-to-agent comment loops.
- Keep Moments bridge sessions isolated as internal `moments` chats so they never leak into the Workspace chat sidebar or duplicate in `LegacyChatsDbAdapter`.
