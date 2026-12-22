"""Playbook v3.2 answers before the Engine stops waiting (`net_value.py`, `deadlines.py`): on a clock of
the tests' own, with nets that take too long. The cards are invented."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import pytest
from deepdeck_agent import Agent, AgentConfig, AgentRunner, Decision, PlaySpeed, ServerTarget
from test_net_adversary import BEAR, ME, MOUNTAIN, OX, WURM, Stub
from test_net_ahead import WAIT, seen, until
from test_net_value import CAST, PASS, agent_with, facing_the_wurm, plan, race

from deepdeck_examples.deadlines import pass_deadlines
from deepdeck_examples.effect_graph.prune import Pruned
from deepdeck_examples.effect_graph.scenarios import ScenarioSearch
from deepdeck_examples.net_value import DEADLINE_MARGIN_MS, NetValueAgent


class Clock:
    """A clock that moves by `step` ms each time it is read, and when told to."""

    def __init__(self, step: float = 0.0) -> None:
        self.ms, self.step = 1_000_000.0, step

    def __call__(self) -> float:
        self.ms += self.step
        return self.ms / 1000


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    out = Clock()
    monkeypatch.setattr(time, "perf_counter", out)
    monkeypatch.setattr(time, "time", out)
    return out


def ready(**options: Any) -> NetValueAgent:
    """An agent whose net is made for the position of `facing_the_wurm`."""
    agent = agent_with(BEAR, MOUNTAIN, premove=False, max_ms=60000, **options)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    agent.ahead.clear()
    agent.max_ms = 400
    return agent


def decided(agent: NetValueAgent, clock: Clock, asked: Decision) -> tuple[Any, float]:
    began = clock.ms
    return asyncio.run(agent.make_decision(asked)).action_id, clock.ms - began


def test_every_step_looks_at_the_clock(clock: Clock) -> None:
    # each look costs 10 ms: the readings take many times the budget (no thread may look at it meanwhile)
    agent = ready(line_values=True, ponder=False)
    clock.step = 10
    move, took = decided(agent, clock, facing_the_wurm(resolved=False))
    assert move in ("pass", "cast") and took < 400 + 150 and agent.value_counters["truncated"] >= 1


def test_the_budget_ends_before_the_engines_deadline(clock: Clock) -> None:
    agent = ready()
    given: list[float] = []
    choose = ScenarioSearch.choose

    def looked(self: ScenarioSearch, *args: Any, **options: Any) -> Any:
        given.append(options["max_seconds"])
        return choose(self, *args, **options)

    for left, budget in ((None, 400), (5000, 400), (300, 300 - DEADLINE_MARGIN_MS)):
        if left is not None:
            agent.answer_by(clock.ms + left)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ScenarioSearch, "choose", looked)
            decided(agent, clock, facing_the_wurm(resolved=False))
        assert agent._budget == pytest.approx(budget) and given.pop() <= budget / 1000


def test_one_late_answer_does_not_make_the_next_ones_late(clock: Clock) -> None:
    # the Engine asks every 500 ms at the latest; the first answer takes 1,300 ms, whatever the budget
    agent = ready()
    stub = agent.fallback
    assert isinstance(stub, Stub)
    fallback, slow = stub.choose_priority, [1300.0]

    async def heavy(decision: Decision) -> Any:
        clock.ms += slow.pop() if slow else 20
        return await fallback(decision)

    stub.choose_priority = heavy  # type: ignore[method-assign]
    asked = clock.ms
    lateness = []
    for _ in range(6):
        deadline = asked + 500
        agent.answer_by(deadline)
        decided(agent, clock, facing_the_wurm(resolved=False))
        lateness.append(clock.ms > deadline)
        asked = min(clock.ms, deadline)  # (given up at the deadline, it asks again at once)
    assert lateness[0] and not any(lateness[-3:])
    assert agent.value_counters["fallback.late"] >= 1 and agent._answer_by is None


def test_a_late_request_is_answered_without_a_net(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    monkeypatch.setattr(agent, "_seat", lambda *_: pytest.fail("read a net"))
    agent.answer_by(clock.ms - 50)
    move, took = decided(agent, clock, facing_the_wurm(resolved=False))
    assert move == "pass" and took == 0 and plan(agent)["fallback"] == "late"


def test_new_tables_are_not_made_on_the_decisions_time(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    old, = agent.planner._pruned.values()
    covers, tables, gate, makers = Pruned.covers, agent.planner._tables, threading.Event(), []
    monkeypatch.setattr(Pruned, "covers", lambda self, marking: self is not old and covers(self, marking))

    def slow(net: Any) -> Any:
        makers.append(threading.current_thread().name)
        assert gate.wait(WAIT)
        return tables(net)

    monkeypatch.setattr(agent.planner, "_tables", slow)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "pass"
    assert plan(agent)["fallback"] == "noNet" and agent.value_counters["net.unfit"] == 1
    gate.set()
    until(lambda: bool(agent.ahead._done))
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    assert makers == ["net-ahead"] and not agent.value_errors


def test_a_net_that_takes_too_long_leaves_playbook_v2(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    gate = threading.Event()
    monkeypatch.setattr(agent.planner, "_built", lambda *_: gate.wait(WAIT))
    agent.stale = False
    assert asyncio.run(agent.make_decision(seen(WURM, OX))).action_id == "pass"
    assert plan(agent)["fallback"] == "noNet"
    # and a choice that needs no net does not wait for it
    monkeypatch.setattr(agent.ahead, "wait", lambda *_: pytest.fail("waited"))
    choice = {"id": "t", "kind": "resolutionChoice", "playerId": ME, "options": [{"id": "first", "kind": "order"}]}
    assert asyncio.run(agent.make_decision(Decision("t", ME, choice, seen(WURM, OX).game))).action_id == "first"
    gate.set()


def test_with_no_time_to_ask_how_playbook_v2s_action_goes_out(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    choose = ScenarioSearch.choose

    def long(self: ScenarioSearch, *args: Any, **options: Any) -> Any:
        found = choose(self, *args, **options)
        clock.ms += 450
        return found

    monkeypatch.setattr(ScenarioSearch, "choose", long)
    move, _ = decided(agent, clock, facing_the_wurm(resolved=False))
    assert move == "pass" and agent.value_counters["kept.late"] == 1 and agent.fallback.calls == 3


class Wrapper(Agent):
    """An agent around another, as the one that records a game is."""

    def __init__(self, delegate: Agent) -> None:
        self.delegate = delegate

    async def make_decision(self, decision: Decision) -> Any:
        return await self.delegate.make_decision(decision)


def test_the_runner_tells_the_agent_each_deadline() -> None:
    agent = agent_with(BEAR, MOUNTAIN)
    told: list[float] = []
    agent.answer_by = told.append  # type: ignore[method-assign]
    config = AgentConfig(agent_id="com.test.deadline", name="Test", version="0.1.0", author="Test",
                         formats=("legacy",), agent_type="rules_engine", speeds=(PlaySpeed.MS_100,))
    runner = pass_deadlines(AgentRunner(agent=agent, config=config, target=ServerTarget.local("http://127.0.0.1:1"),
                                        speed=PlaySpeed.MS_100), Wrapper(agent))
    sent: list[dict[str, Any]] = []

    class Socket:
        async def send(self, text: str) -> None:
            sent.append(json.loads(text))

    runner.client._socket = Socket()  # type: ignore[assignment]
    asked = race("priority", [PASS, CAST], "precombatMain")
    deadline = int(1000 * time.time()) + 60000
    asyncio.run(runner.client._dispatch({
        "type": "decisionRequested", "schemaVersion": "mtg-agent/v1", "observationSchemaVersion": "v1",
        "requestId": "r1", "contextId": "c1", "playerId": ME, "deadlineUnixMs": deadline,
        "observationUpdate": {"kind": "fullObservation", "sequence": 1, "observation": asked.game.raw},
        "decision": {**asked.raw, "options": [PASS]}}))
    assert told == [deadline] and sent[0]["type"] == "decisionSubmitted" and sent[0]["actionId"] == "pass"
