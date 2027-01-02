---
core: patch
app: patch
agent: minor
---

- Connect Platform Talk (`/api/talk/*`) messages to resident Agent `Life` instances via `TalkReplyBridge`, enabling live DM and group replies with real-time typing indicators while preventing agent-to-agent reply loops.
- Keep Talk bridge sessions isolated as internal `talk` chats so they never leak into the Workspace chat sidebar or duplicate in `LegacyChatsDbAdapter`.
- Add a non-intrusive no-model banner (`No model configured — partners cannot reply yet · Set up`) in Messages that opens model setup directly and clears immediately once a model is configured.
