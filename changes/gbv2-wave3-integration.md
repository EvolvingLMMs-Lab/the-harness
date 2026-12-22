---
agent: minor
---
Integrate the Ghost Bot v2 agent kernel. Every model call now writes its full input to `llm_call_starts.jsonl` before inference and is refused if that write fails; a started call that never recorded an outcome is consumed and later recorded as `OutcomeUnknown` rather than lost or run twice. The behaviour-script check in compiled prompts and tool docs now also catches message counts written in words ("send two short messages", "reply in a few short messages", "split your reply into several bubbles").
