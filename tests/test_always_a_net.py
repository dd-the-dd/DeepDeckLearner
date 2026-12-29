"""A decision has at least its own cards to play from, however slow the machine and large the deck's net
(`NetValueAgent._at_hand`). The cards have the rules the Engine compiled."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

from test_net_adversary import ME
from test_net_value import LAND, PASS, agent_with, race

from deepdeck_examples.effect_graph.pace import breathe
from deepdeck_examples.net_ahead import Ahead
from deepdeck_examples.net_value import AT_HAND, NetValueAgent

CARDS = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]
DECK = [CARDS[name] for name in ("Bayou", "Breeding Pool", "Bloodstained Mire", "Ancient Tomb", "Cabal Therapy",
                                 "Atraxa, Grand Unifier")]
HAND = ("Bayou", "Cabal Therapy", "Atraxa, Grand Unifier")
WAIT = 30.0


def opening(**me: Any) -> Any:
    """My first main phase, a land to play."""
    asked = race("priority", [PASS, {**LAND, "cardInstanceId": "h0", "label": "Play Bayou"}], "precombatMain")
    asked.game.raw["players"][0].update(landPlaysRemaining=1, battlefield=[], life=20, hand=[
        {"instanceId": f"h{i}", "definition": {**CARDS[name]}} for i, name in enumerate(HAND)], **me)
    asked.game.raw["players"][1].update(battlefield=[])
    return asked


def beside(agent: NetValueAgent, monkeypatch: Any, **sizes: threading.Event) -> list[int]:
    """Nothing made beside the decisions is ready before its gate opens; the sizes of the decks built."""
    built, here, asked = agent.planner._built, threading.current_thread(), []

    def slow(deck: Any, *given: Any) -> Any:
        asked.append(len(deck))
        if threading.current_thread() is not here:
            assert sizes.get("all", sizes.get(f"of{len(deck)}", threading.Event())).wait(WAIT)
        return built(deck, *given)

    monkeypatch.setattr(agent.planner, "_built", slow)
    return asked


def names(key: frozenset[str]) -> set[str]:
    return {name for name in key if name in CARDS}


def test_with_nothing_made_beside_it_the_decision_makes_a_net_of_what_it_can_play(monkeypatch: Any) -> None:
    agent, gate = agent_with(*DECK, premove=False, max_ms=400), threading.Event()
    beside(agent, monkeypatch, all=gate)
    built = agent.planner._built

    def heavy(*given: Any) -> Any:
        if threading.current_thread() is threading.main_thread():
            time.sleep(0.6)  # (more than the whole decision has)
        return built(*given)

    monkeypatch.setattr(agent.planner, "_built", heavy)
    try:
        asyncio.run(agent.make_decision(opening()))
    finally:
        gate.set()
    count = agent.value_counters
    assert count["net.atHand"] == 1 and not count["fallback.noNet"] and not count["noTime"]
    assert agent.explain() is not None
    (key,) = (k for k in agent.planner._nets if AT_HAND in k)
    assert names(key) == {"Bayou", "Cabal Therapy"}  # (one mana in sight: Atraxa waits for the larger net)


def test_what_a_decision_began_the_next_one_reads(monkeypatch: Any) -> None:
    agent, gate = agent_with(*DECK, premove=False, max_ms=400), threading.Event()
    beside(agent, monkeypatch, of4=gate)  # (the hand and the lands a fetch finds; the deck's own net never comes)
    asyncio.run(agent.make_decision(opening()))
    gate.set()
    limit = time.monotonic() + WAIT
    while not agent.near.job_ms and time.monotonic() < limit:
        time.sleep(0.005)
    asyncio.run(agent.make_decision(opening()))
    made = [names(k) for k in agent.planner._nets if AT_HAND in k]
    assert {"Bayou", "Breeding Pool", "Cabal Therapy", "Atraxa, Grand Unifier"} in made
    assert agent.value_counters["net.atHand"] == 2 and not agent.value_counters["fallback.noNet"]


def test_a_job_that_cannot_wait_takes_the_place_of_the_one_that_runs() -> None:
    ahead, began = Ahead(), threading.Event()

    def long() -> None:
        while True:
            began.set()
            breathe()
            time.sleep(0.001)

    first = ahead.ask("wide", long)
    assert began.wait(WAIT)
    assert ahead.ask("near", lambda: "made", now=True).wait(WAIT)
    assert first.done and [(job.key, job.value) for job in ahead.finished()] == [("near", "made")]


def test_the_cards_there_are_those_of_the_seat_that_decides() -> None:
    agent = agent_with(*DECK)
    now, near, wide = (agent._there(opening().game.raw, ME, size) for size in range(3))
    assert names(now.key) < names(near.key) < names(wide.key) == set(names(near.key)) | {"Bloodstained Mire", "Ancient Tomb"}
