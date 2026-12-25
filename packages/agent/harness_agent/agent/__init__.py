"""The Agent of a world: its behavior tree, its blackboard and its memory, how a tick walks the tree, how a node wakes the
model, and how the tree changes by itself: its thresholds (`thresholds`), the nodes that grow and that split (`growth`).

`INITIAL_AGENT` is given to `create_initial_objects`, and an `AgentExecutions` to `open_world` as `go_on`. The model is no part of
the Agent: the code that opens the world gives the function that has it execute (`wake.Ask`)."""

from __future__ import annotations

from harness_agent.agent.executions import AgentExecutions
from harness_agent.agent.initial import INITIAL_AGENT
from harness_agent.agent.tick import Tick
from harness_agent.agent.wake import Ask, Reply, Wake

__all__ = ["INITIAL_AGENT", "AgentExecutions", "Ask", "Reply", "Tick", "Wake"]
