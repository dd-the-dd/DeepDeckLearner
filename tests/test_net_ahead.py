"""What Playbook v3.2 does beside its decisions (`net_ahead.py`, `net_value.py`): the nets it will need,
thinking on, and what it reads first. The cards are invented."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from deepdeck_agent import Decision
from test_net_adversary import (
    BEAR,
    FINISH,
    ME,
    MOUNTAIN,
    OX,
    THEM,
    WURM,
    Stub,
    attack,
    card,
    creature,
)
from test_net_value import PASS, agent_with, facing_the_wurm, plan, race

from deepdeck_examples.effect_graph.cast_profile import _walk
from deepdeck_examples.effect_graph.mover import Mover, _form, _shape, mana_classes
from deepdeck_examples.effect_graph.pace import breathe, paced
from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net
from deepdeck_examples.effect_graph.petri_build_casts import CastsBuilder
from deepdeck_examples.effect_graph.petri_net import _transition_key, _transition_outline
from deepdeck_examples.effect_graph.prune import prune
from deepdeck_examples.effect_graph.scenarios import ScenarioSearch
from deepdeck_examples.effect_graph.win_share import OutOfTime
from deepdeck_examples.net_ahead import Ahead
from deepdeck_examples.net_value import NetValueAgent, _resolved

WAIT = 30.0
"""Seconds a test waits for the thread before it fails."""


def until(done: Callable[[], bool]) -> None:
    limit = time.monotonic() + WAIT
    while not done():
        assert time.monotonic() < limit, "the thread did not get there"
        time.sleep(0.005)


def told(agent: NetValueAgent) -> tuple[Any, ...]:
    found = agent.explain()
    assert found is not None
    return found["move"], found["value"], found["lines"], found["scenarios"], found["width"]


# -- the thread


def test_a_job_is_made_once_and_the_newest_one_waiting_replaces_the_others() -> None:
    ahead, gate, made = Ahead(), threading.Event(), []

    def job(name: str) -> Callable[[], str]:
        def make() -> str:
            assert gate.wait(WAIT)
            made.append(name)
            return name
        return make

    first = ahead.ask("a", job("a"))
    until(lambda: first.began is not None)
    skipped, last = ahead.ask("b", job("b")), ahead.ask("c", job("c"))
    assert ahead.ask("a", job("again")) is first and ahead.ask("c", job("again")) is last
    gate.set()
    assert last.wait(WAIT) and first.value == "a" and last.value == "c" and not skipped.done and made == ["a", "c"]
    assert ahead.finished() == [first, last] and ahead.finished() == []
    assert ahead.ask("c", job("new")) is not last


def test_a_job_stands_still_while_a_decision_reads() -> None:
    ahead, count = Ahead(), [0]
    began, stop = threading.Event(), threading.Event()

    def make() -> str:
        while not stop.is_set():
            breathe()
            count[0] += 1
            began.set()
            time.sleep(0.001)
        return "made"

    job = ahead.ask("a", make)
    assert began.wait(WAIT)
    with ahead.held():
        time.sleep(0.05)  # (it is at its next breath by now)
        still = count[0]
        stop.set()
        time.sleep(0.05)
        assert count[0] == still and not job.done
    assert job.wait(WAIT) and job.value == "made" and 0.04 <= job.held < WAIT
    until(lambda: bool(ahead.job_ms))
    breathe()  # (no other thread is held)


def test_a_net_made_with_stops_is_the_same_net() -> None:
    def made() -> tuple[Any, Any]:
        net = build_petri_net([BEAR, OX, MOUNTAIN], [WURM, MOUNTAIN])
        return net.to_dict(), mana_classes(net, [t for t in net.transitions.values() if t.kind == "mana"])[0]

    stops = [0]

    def wait() -> None:
        stops[0] += 1

    alone = made()
    with paced(wait):
        assert made() == alone
    assert stops[0] > len(alone[0]["transitions"])


def test_the_build_is_held_during_the_reading_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = agent_with(BEAR, MOUNTAIN)
    choose, free = ScenarioSearch.choose, []

    def looked(*args: Any, **options: Any) -> Any:
        free.append(agent.ahead._free.is_set())
        return choose(*args, **options)

    monkeypatch.setattr(ScenarioSearch, "choose", looked)
    asyncio.run(agent.make_decision(facing_the_wurm(resolved=False)))
    assert free and not free[0] and agent.ahead._free.is_set()


def test_a_job_that_fails_says_why_and_the_thread_goes_on() -> None:
    ahead = Ahead()
    failed = ahead.ask("a", lambda: 1 // 0)
    assert failed.wait(WAIT) and isinstance(failed.error, ZeroDivisionError)
    assert ahead.ask("b", lambda: 2).wait(WAIT)


def test_a_pause_ends_a_thought_before_it_returns() -> None:
    ahead, began, ended = Ahead(), threading.Event(), threading.Event()

    def thought(halted: Callable[[], bool]) -> None:
        began.set()
        while not halted():
            time.sleep(0.001)
        ended.set()

    ahead.think(thought)
    assert began.wait(WAIT)
    ahead.pause()
    assert ended.is_set()
    # and a job does not wait for a thought to end by itself
    began.clear()
    ended.clear()
    ahead.think(thought)
    assert began.wait(WAIT)
    assert ahead.ask("a", lambda: 1).wait(WAIT) and ended.is_set()


# -- the nets


def seen(*bodies: dict[str, Any]) -> Decision:
    asked = facing_the_wurm(resolved=False)
    asked.game.raw["players"][1]["battlefield"] = [card(f"x{i}", b, THEM) for i, b in enumerate(bodies)]
    return asked


def test_a_net_made_beside_the_decisions_is_the_one_a_full_build_gives() -> None:
    agent = agent_with(BEAR, MOUNTAIN)
    asyncio.run(agent.make_decision(seen(WURM, OX)))
    assert agent.value_counters["net.ahead"] == 1 and not agent.value_errors
    (net, _), = agent.planner._nets.values()
    deck = [{**c, "quantity": 1} for c in (BEAR, MOUNTAIN)]
    full = build_petri_net(deck, [card("x", b, THEM)["definition"] for b in (WURM, OX)],
                           known_depth=agent.planner._known_depth)
    assert net.to_dict() == full.to_dict() and list(net.transitions) == list(full.transitions)
    assert net.kinds == full.kinds and list(net.places) == list(full.places)


def test_with_time_enough_nothing_done_beside_changes_a_value() -> None:
    values = []
    for on in (True, False):
        agent = agent_with(BEAR, MOUNTAIN, line_values=True, max_ms=600000, background=on, stale=on, ponder=on, early=on)
        moves = []
        for asked in (seen(WURM), seen(WURM, OX)):
            response = asyncio.run(agent.make_decision(asked))
            moves.append((response.action_id, told(agent)))
            agent._plan = None
        assert not any(agent.value_counters[k] for k in ("fallback.error", "net.failed", "net.stale"))
        values.append(moves)
    assert values[0] == values[1]


def test_while_its_net_is_made_a_decision_is_weighed_on_the_last_one(monkeypatch: Any) -> None:
    agent = agent_with(BEAR, MOUNTAIN, premove=False)
    asyncio.run(agent.make_decision(seen(WURM)))
    gate, build = threading.Event(), agent.planner._built

    def slow(*given: Any) -> Any:
        assert gate.wait(WAIT)
        return build(*given)

    monkeypatch.setattr(agent.planner, "_built", slow)
    agent.max_ms = 400
    asyncio.run(agent.make_decision(seen(WURM, OX)))
    assert agent.value_counters["net.stale"] == 1 and agent.explain() is not None
    # its tables were made for a creature it does not know: nothing was pruned nor built again
    assert agent.planner.counters["prune.built"] == 0
    # without a net to stand in, Playbook v2 decides
    agent.stale = False
    asyncio.run(agent.make_decision(seen(WURM, OX)))
    assert plan(agent)["fallback"] == "noNet" and agent.value_counters["net.stale"] == 1
    gate.set()
    agent.max_ms = 60000
    asyncio.run(agent.make_decision(seen(WURM, OX)))
    assert agent.explain() is not None and agent.value_counters["net.ahead"] == 2 and not agent.value_errors


@pytest.mark.parametrize("body", [
    creature("Newcomer", 3, 3),
    {**creature("Relic", 0, 0), "typeLine": "Artifact"},
    {**creature("Charm", 0, 0), "typeLine": "Enchantment"},
    {**creature("Field", 0, 0), "typeLine": "Land"},
    {**creature("Trick", 0, 0), "typeLine": "Instant"},
], ids=lambda body: body["typeLine"])
def test_a_net_stands_in_for_the_next_one_without_new_tables(body: dict[str, Any], monkeypatch: Any) -> None:
    agent = agent_with(BEAR, MOUNTAIN, premove=False, stub=Stub())
    asyncio.run(agent.make_decision(seen(WURM)))
    monkeypatch.setattr(agent.planner, "_built", lambda *_: threading.Event().wait(2))
    agent.max_ms = 400
    asked = seen(WURM)
    new = card("n1", body, THEM)
    asked.game.raw["players"][1]["graveyard" if body["typeLine"] == "Instant" else "battlefield"].append(new)
    asyncio.run(agent.make_decision(asked))
    assert agent.value_counters["net.stale"] == 1 and agent.planner.counters["prune.built"] == 0


def test_a_pruned_net_covers_a_card_it_does_not_know_only_when_told(net: PetriNet) -> None:
    empty = {"Alive:me": 1.0, "Alive:opponent": 1.0}
    stranger, known = {**empty, "bf:opponent:Nobody": 1.0}, {**empty, "bf:me:Ox": 1.0}
    assert prune(net, [empty]).covers(empty) and not prune(net, [empty]).covers(stranger)
    told = prune(net, [empty], strangers=True)
    assert told.covers(stranger) and not told.covers(known)


def test_a_card_of_theirs_on_the_stack_has_its_net_made_before_it_resolves() -> None:
    agent = agent_with(BEAR, MOUNTAIN)
    asyncio.run(agent.make_decision(seen(WURM)))
    cast = seen(WURM)
    cast.game.raw["stack"] = [{"id": "s1", "controller": THEM, "card": card("x9", OX, THEM)}]
    asyncio.run(agent.make_decision(cast))
    until(lambda: any(job.value is not None for job in list(agent.ahead._done.values())))
    asyncio.run(agent.make_decision(seen(WURM, OX)))
    assert agent.value_counters["net.ahead"] == 2 and agent.value_counters["net.waited"] <= 1


def test_what_resolves_goes_where_its_type_sends_it() -> None:
    raw = seen(WURM).game.raw
    assert _resolved(raw, ME) is raw
    trick = {"instanceId": "t", "definition": {"name": "Trick", "typeLine": "Instant"}}
    raw["stack"] = [{"controller": THEM, "card": trick}, {"controller": THEM, "card": card("o", OX, THEM)},
                    {"controller": ME, "card": card("b", BEAR, ME)}, {"controller": THEM, "sourceCardId": "x0"}]
    mine, theirs = _resolved(raw, ME)["players"]
    assert mine == raw["players"][0]
    assert [c["instanceId"] for c in theirs["battlefield"]] == ["x0", "o"] and theirs["graveyard"] == [trick]
    assert len(raw["players"][1]["battlefield"]) == 1  # (the observation itself is not written to)


# -- the reading


def wide(**options: Any) -> tuple[NetValueAgent, Decision]:
    """Six kinds of creatures a side: more declarations than a short budget reads."""
    bodies = [creature(f"Body{i}", 1 + i % 4, 1 + (i * 3) % 5) for i in range(6)]
    agent = agent_with(*bodies, premove=False, line_values=True, **options)
    asked = race("attackers", [*(attack(f"m{i}", b["name"]) for i, b in enumerate(bodies)), FINISH])
    asked.game.raw["turnNumber"] = 5
    me, them = asked.game.raw["players"]
    me.update({"life": 20, "battlefield": [card(f"m{i}", b, ME) for i, b in enumerate(bodies)]})
    them["battlefield"] = [card(f"t{i}", b, THEM) for i, b in enumerate(bodies)]
    return agent, asked


def test_a_reading_the_clock_cut_goes_on_until_the_next_decision() -> None:
    agent, asked = wide()
    asyncio.run(agent.make_decision(race("attackers", [FINISH])))
    agent.ahead.pause()
    agent.stale = False
    agent.max_ms = 60000
    seat = agent._seat(asked)
    evaluator = agent._search(seat.net, seat.andor).e
    agent.max_ms = 100
    asyncio.run(agent.make_decision(asked))
    known = len(evaluator._turns)
    until(lambda: len(evaluator._turns) > known)
    agent.ahead.pause()
    assert agent.ahead.thought_ms > 0 and evaluator.halted is None and evaluator.deadline is None
    asyncio.run(agent.on_game_end({}))
    assert agent._rest is None


def test_the_listing_cut_short_still_leaves_the_wanted_line_and_its_rival(monkeypatch: Any) -> None:
    agent = agent_with(BEAR, MOUNTAIN)
    asked = facing_the_wurm(resolved=False)
    seat_of = agent._seat
    agent._started = time.perf_counter()
    seat = seat_of(asked)
    search = agent._search(seat.net, seat.andor)
    listed = ScenarioSearch._my_lines

    def cut(self: ScenarioSearch, root: Any, settled: bool, moves: int) -> Any:
        if moves > 1:
            raise OutOfTime
        return listed(self, root, settled, moves)

    monkeypatch.setattr(ScenarioSearch, "_my_lines", cut)
    casts = lambda line: line.plays == 1  # noqa: E731
    without = search.choose(seat.marking, settled=True, moves=2, prefer=casts, max_seconds=60)
    assert without.best is None and without.truncated
    kept = search.choose(seat.marking, settled=True, moves=2, prefer=casts, max_seconds=60, early=True)
    assert kept.best is not None and kept.best.plays == 1 and kept.truncated
    assert kept.best_of(lambda line: line.plays == 0) is not None and kept.width == 2


def test_reading_early_changes_no_value() -> None:
    for marked in (facing_the_wurm(resolved=False), race("attackers", [attack("b1", "Bear"), FINISH])):
        both = []
        for early in (False, True):
            agent = agent_with(BEAR, MOUNTAIN, line_values=True, early=early, max_ms=600000)
            asyncio.run(agent.make_decision(marked))
            both.append(told(agent))
        assert both[0] == both[1]


# -- the same net and tables, built faster


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net([{**c, "quantity": 2} for c in (BEAR, OX, MOUNTAIN)], [{**WURM, "quantity": 2}])


def test_two_moves_told_apart_by_the_quick_look_are_two_moves(net: PetriNet) -> None:
    moves = list(net.transitions.values())
    for quick, exact in ((_transition_outline, _transition_key), (_shape, _form)):
        by_key: dict[Any, set[Any]] = {}
        for t in moves:
            by_key.setdefault(exact(t), set()).add(quick(t))
        assert all(len(looks) == 1 for looks in by_key.values())


def test_movers_that_share_the_mana_classes_have_their_own_ones(net: PetriNet) -> None:
    shared: dict[Any, Any] = {}
    for player in net.players:
        alone = Mover(net, player, relevant=None, own_turn_moves=True)
        for _ in range(2):
            mover = Mover(net, player, relevant=None, own_turn_moves=True, classes=shared)
            assert (mover.mana_group, mover.groups) == (alone.mana_group, alone.groups)
    assert len(shared) == len(net.players)


def test_walking_a_rule_gives_each_mapping_before_what_it_holds() -> None:
    rule = {"n": 0, "a": [{"n": 1, "b": {"n": 2}}, "x", [{"n": 3}]], "c": {"n": 4, "d": None}}
    assert [found["n"] for found in _walk(rule)] == [0, 1, 2, 3, 4]
    assert list(_walk(None)) == [] and list(_walk("x")) == []


def test_a_rule_that_puts_nothing_on_a_creature_has_no_variants(monkeypatch: Any) -> None:
    # the short cut and the long way give the same net
    grow = {**card("g", BEAR, ME)["definition"], "name": "Grow", "typeLine": "Instant", "manaCost": "{G}", "rules": [
        {"kind": "spellAbility", "effects": [{"kind": "drawCards", "count": 1, "player": {"kind": "controller"}}]}]}
    deck = [{**c, "quantity": 2} for c in (BEAR, MOUNTAIN, grow)]
    short = build_petri_net(deck, [])
    monkeypatch.setattr(CastsBuilder, "_puts_on_creatures", lambda self, rule: True)
    assert build_petri_net(deck, []).to_dict() == short.to_dict()


def test_a_forced_pass_needs_no_net() -> None:
    agent = NetValueAgent(Stub(), line_values=False)
    agent.use_deck([{**BEAR, "quantity": 1}])
    assert asyncio.run(agent.make_decision(race("priority", [PASS], "precombatMain"))).action_id == "pass"
    assert not agent.value_errors
