"""Playbook v3.2 with a time for the turn (`NetValueAgent.turn_ms`), on a clock of the tests' own. The cards
are invented."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from test_net_adversary import BEAR, MOUNTAIN
from test_net_value import agent_with, facing_the_wurm
from test_net_value_deadline import Clock, clock, decided

from deepdeck_examples.effect_graph.scenarios import Choice, ScenarioSearch
from deepdeck_examples.net_value import DEADLINE_MARGIN_MS, NetValueAgent

__all__ = ["clock"]


def ready(turn_ms: float | None = 10_000) -> NetValueAgent:
    """An agent with its net made, and no plan to follow: each decision is weighed."""
    agent = agent_with(BEAR, MOUNTAIN, premove=False, ponder=False, max_ms=60000)
    asyncio.run(agent.make_decision(facing_the_wurm(resolved=False)))
    agent.ahead.clear()
    agent.max_ms, agent.turn_ms, agent._turn = 400, turn_ms, (0, 0.0)
    return agent


def slow(monkeypatch: pytest.MonkeyPatch, clock: Clock, *, full: float) -> list[float]:
    """A reading that needs `full` ms, or takes all it is given: the times it was given."""
    given: list[float] = []
    choose = ScenarioSearch.choose

    def timed(self: ScenarioSearch, *args: Any, **options: Any) -> Choice:
        ms = 1000 * options["max_seconds"]
        given.append(round(ms))
        found = choose(self, *args, **{**options, "max_seconds": 60.0})
        clock.ms += min(ms, full)
        found.cut = ms < full
        return found

    monkeypatch.setattr(ScenarioSearch, "choose", timed)
    return given


def test_the_first_decisions_leave_time_for_the_later_ones(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    slow(monkeypatch, clock, full=1e9)
    budgets, took = [], []
    for _ in range(8):
        took.append(decided(agent, clock, facing_the_wurm(resolved=False))[1])
        budgets.append(agent._budget)
    assert budgets[0] == 5000 and budgets[1] == pytest.approx((10_000 - took[0]) / 2)
    assert budgets == sorted(budgets, reverse=True) and budgets[-1] == 400  # never less than without
    assert all(t <= b for t, b in zip(took, budgets, strict=True)) and sum(took[:4]) < 10_000


def test_a_new_turn_has_its_own_time_and_the_deadline_bounds_it(clock: Clock) -> None:
    agent = ready()
    asked = facing_the_wurm(resolved=False)
    agent._turn = (asked.game.turn, 9_900.0)
    decided(agent, clock, asked)
    assert agent._budget == 400
    asked.game.raw["turnNumber"] = asked.game.turn + 2
    decided(agent, clock, asked)
    assert agent._budget == 5000
    agent._turn = (0, 0.0)
    agent.answer_by(clock.ms + 1500)
    decided(agent, clock, asked)
    assert agent._budget == pytest.approx(1500 - DEADLINE_MARGIN_MS)


def test_it_is_off_by_default_and_a_decision_is_read_once(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPDECK_NET_VALUE_TURN_MS", raising=False)
    assert agent_with(BEAR).turn_ms is None
    agent = ready(None)
    given = slow(monkeypatch, clock, full=1e9)
    decided(agent, clock, facing_the_wurm(resolved=False))
    record = agent.decision_record()
    assert given == [360] and agent._budget == 400 and record is not None and "quick" not in record
    for said, ms in (("10000", 10_000), ("0", None), ("much", None), ("inf", None)):
        monkeypatch.setenv("DEEPDECK_NET_VALUE_TURN_MS", said)
        assert agent_with(BEAR).turn_ms == ms
    assert agent_with(BEAR, turn_ms=3000).turn_ms == 3000


def test_the_record_keeps_the_choice_without_the_added_time(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    given = slow(monkeypatch, clock, full=1000)
    move, took = decided(agent, clock, facing_the_wurm(resolved=False))
    record = agent.decision_record()
    assert record is not None and given == [360, 4600] and took == 1360
    assert move == "cast" and record["ms"] == 1360 and record["budget"] == 5000 and record["moves"] == 2
    quick = record["quick"]
    assert quick["changed"] is False and quick["ms"] == 360 and quick["best"] == record["best"][0]
    assert {"readings", "width", "lines", "policy", "plays", "limits"} <= set(quick)
    # done in the time it has without: not read again
    given.clear()
    slow(monkeypatch, clock, full=0)
    decided(agent, clock, facing_the_wurm(resolved=False))
    assert len(given) == 1


def test_a_choice_the_time_changed_says_so(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = ready()
    choose, calls = ScenarioSearch.choose, []

    def late(self: ScenarioSearch, *args: Any, **options: Any) -> Choice:
        found = choose(self, *args, **{**options, "max_seconds": 60.0})
        calls.append(found)
        if len(calls) == 1:  # the best line was not read yet
            found.lines = [line for line in found.lines if line is not found.best]
            found.best, found.cut = found.best_of(lambda line: True), True
        return found

    monkeypatch.setattr(ScenarioSearch, "choose", late)
    move, _ = decided(agent, clock, facing_the_wurm(resolved=False))
    record = agent.decision_record()
    assert record is not None and move == "cast" and len(calls) == 2
    assert record["quick"]["changed"] is True and record["quick"]["best"] != record["best"][0]


def test_a_reading_names_what_limited_it() -> None:
    agent = agent_with(BEAR, MOUNTAIN)
    asyncio.run(agent.make_decision(facing_the_wurm(resolved=False)))
    assert agent._choice is not None and not agent._choice.limits
    seat = agent._seat(facing_the_wurm(resolved=False))
    search = agent._search(seat.net, seat.andor)
    search.max_lines = 1
    assert search.choose(seat.marking, settled=True, max_seconds=60).limits == {"lines"}
