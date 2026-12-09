---
external-agents: patch
---

Clear stale `end_turn_silent` suppression state inside multi-wakeup ACP turns when the agent resumes with a new tool call, a failed or explicit `send` host call, or a subsequent message wave, so resumed live streaming, commentary, and final replies are never swallowed while genuine final silent endings and parallel tool batches remain silent.
