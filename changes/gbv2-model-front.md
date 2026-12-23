---
agent: minor
---
`harness_agent.runtime.model_front` builds what the new agent core puts in front of the model (`build_model_input`: who the agent is, the thing it went to, what arrived there, the neighbours, its own unused things, the conversation, and the actions declared there) and reads the answer (`read_answer`: one JSON list of offered actions, anything else is a rejection with its reason). Content of a private conversation appears only when the agent is in that same conversation, and a system text or action declaration that tells the agent how to behave is refused. Nothing runs on it yet.
