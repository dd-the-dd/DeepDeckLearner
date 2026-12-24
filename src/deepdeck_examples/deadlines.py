"""Telling an agent when the Engine stops waiting for each of its answers.

The Engine's request says it (`deadlineUnixMs`), the agent SDK keeps it to itself: it gives the agent
the decision alone, one request after another. So an agent that is late once starts on the next request
with part of its time gone, does not know it, and is late again. `pass_deadlines` gives the deadline of
each request to an agent that asks for it (a method `answer_by`), just before the decision.
"""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Agent, AgentRunner


def pass_deadlines(runner: AgentRunner, playing: Agent) -> AgentRunner:
    """`runner`, whose agent `playing` is told each request's deadline when it has an `answer_by` (itself,
    or the agent it wraps: `delegate`)."""
    agent: Any = playing
    while agent is not None and not callable(getattr(agent, "answer_by", None)):
        agent = getattr(agent, "delegate", None)
    if agent is None:
        return runner
    client: Any = runner.client
    decide = client._decision

    async def timed(payload: dict[str, Any]) -> None:
        deadline = payload.get("deadlineUnixMs")
        if isinstance(deadline, int | float) and not isinstance(deadline, bool):
            agent.answer_by(float(deadline))
        await decide(payload)

    client._decision = timed
    return runner
