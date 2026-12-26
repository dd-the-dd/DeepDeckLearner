"""Blocks when several creatures share a name, or a kind of the net: the net reads one size for them all, their
average, and the declaration is made on the creatures themselves."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.block_rescue import saving_block
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision
from deepdeck_examples.effect_graph.search import SearchResult
from deepdeck_examples.effect_graph.win_share import NO_LANDMARKS
from deepdeck_examples.net_planner import NetPlannerAgent
from deepdeck_examples.net_tree import TurnTreeAgent, deck_list
from deepdeck_examples.net_value import NetValueAgent


def body(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}{G}", "power": str(power),
            "toughness": str(toughness), "rules": []}


BEAR, DRAKE = body("Bear", 2, 2), body("Drake", 3, 3)


def creature(at: str, printed: dict[str, Any], *, plus: int = 0, tapped: bool = False) -> dict[str, Any]:
    owner = "you" if at.startswith("a") else "me"
    return {"instanceId": at, "owner": owner, "controller": owner, "definition": printed, "tapped": tapped,
            "counters": {"+1/+1": plus} if plus else {}}


def attacked(mine: list[dict[str, Any]], theirs: list[dict[str, Any]], *, life: int,
             pairs: list[tuple[str, str]] | None = None, stats: dict[str, Any] | None = None,
             declared: dict[str, str] | None = None, at: str = "player") -> Decision:
    """My blocks against `theirs`, all attacking. `pairs`: the blocks on offer (all of them by default)."""
    declared = declared or {}
    defender = {"player": {"playerId": "me"}} if at == "player" else {"planeswalker": {"instanceId": at}}
    raw = {"turnNumber": 9, "activePlayer": 1, "step": "declareBlockers", "stack": [], "calculatedStats": stats or {},
           "combat": {"attackers": [{"attackerId": a["instanceId"], "defender": defender} for a in theirs],
                      "blockers": [{"blockerId": b, "attackerId": a} for b, a in declared.items()]},
           "players": [{"id": "me", "life": life, "hand": [], "battlefield": mine, "library": [{}] * 20},
                       {"id": "you", "life": 20, "hand": [], "battlefield": theirs, "library": [{}] * 20}]}
    offered = pairs if pairs is not None else \
        [(b["instanceId"], a["instanceId"]) for b in mine if not b["tapped"] for a in theirs]
    options = [{"id": f"{b}>{a}", "kind": "declareBlocker", "label": f"{b} blocks {a}", "cardInstanceId": b,
                "blockerId": b, "attackerId": a} for b, a in offered if b not in declared]
    options.append({"id": "finish", "kind": "finishBlockers", "label": "Finish"})
    return Decision("d", "me", {"id": "d", "kind": "blockers", "options": options, "playerId": "me"}, Game(raw, "me"))


class Quiet(Agent):
    async def make_decision(self, decision: Decision) -> Any:
        raise AssertionError("not asked")


def saved(decision: Decision) -> str | None:
    action = saving_block(decision)
    return action.id if action is not None else None


def test_the_untapped_twin_blocks_when_the_average_size_says_every_block_loses() -> None:
    """At 3 life against two attackers of one name, a 2/2 and a 5/5: the net reads 3.5 each, so it dies whichever
    is blocked. Mine are two copies too, the tapped one larger."""
    agent = NetValueAgent(Quiet(), max_ms=20_000, background=False)
    agent.use_deck([DRAKE] * 20)
    decision = attacked([creature("tapped", DRAKE, plus=8, tapped=True), creature("free", DRAKE, plus=3)],
                        [creature("a-small", BEAR), creature("a-big", BEAR, plus=3)], life=3)
    assert asyncio.run(agent.make_decision(decision)).action_id == "free>a-big"
    assert agent.planner.counters["savingBlock"] == 1


def test_a_block_is_made_only_when_it_is_enough() -> None:
    theirs = [creature("a1", BEAR), creature("a2", DRAKE)]
    blocker = [creature("b", BEAR)]
    assert saved(attacked(blocker, theirs, life=6)) is None  # (5 damage)
    assert saved(attacked(blocker, theirs, life=5)) == "b>a2"
    assert saved(attacked(blocker, theirs, life=2)) is None  # (2 still come)
    assert saved(attacked(blocker, theirs, life=5, pairs=[("b", "a1")])) == "b>a1"  # (it cannot block the other)
    assert saved(attacked(blocker, theirs, life=2, at="walker")) is None


def test_the_blockers_are_shared_out_among_the_attackers() -> None:
    """The one that may block both leaves the largest to the one that can block nothing else."""
    theirs = [creature("a1", BEAR), creature("a2", DRAKE)]
    mine = [creature("b1", BEAR), creature("b2", BEAR)]
    pairs = [("b1", "a2"), ("b1", "a1"), ("b2", "a2")]
    assert saved(attacked(mine, theirs, life=1, pairs=pairs)) == "b2>a2"
    assert saved(attacked(mine, theirs, life=1, pairs=pairs, declared={"b2": "a2"})) == "b1>a1"


@pytest.mark.parametrize(("keywords", "life", "block"), [
    (["trample"], 5, "b>a1"), (["trample"], 3, None), (["menace"], 5, None), (["doubleStrike"], 10, "b>a1"),
    (["trample", "deathtouch"], 5, "b>a1"), (["trample", "deathtouch"], 4, None), (["infect"], 1, None)])
def test_what_goes_through_a_block_is_counted(keywords: list[str], life: int, block: str | None) -> None:
    stats = {"a1": {"currentPower": 5, "currentToughness": 5, "keywords": keywords}}
    assert saved(attacked([creature("b", BEAR)], [creature("a1", BEAR)], life=life, stats=stats)) == block


@pytest.mark.parametrize(("sure", "listed", "answer"), [
    (True, {"bear"}, "finish"), (False, {"bear"}, "b>a1"), (True, set(), "b>a1")])
def test_a_sure_win_is_left_alone_when_the_net_names_the_attackers(
        sure: bool, listed: set[str], answer: str, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = NetPlannerAgent(Quiet())
    monkeypatch.setattr(agent, "_explain", lambda *a, **k: None)
    agent._combat = {"key": "blockers:9", "todo": [], "listed": listed, "net": None, "sure": sure,
                     "result": SearchResult("found", [])}
    decision = attacked([creature("b", BEAR)], [creature("a1", BEAR)], life=2)
    assert asyncio.run(agent._combat_step(decision)).action_id == answer


def test_of_two_copies_the_right_ones_are_declared() -> None:
    """The largest attacker of the name, blocked by the smallest copy that kills it and lives."""
    mine = [creature("b-largest", DRAKE, plus=9), creature("b-small", DRAKE), creature("b-enough", DRAKE, plus=3)]
    decision = attacked(mine, [creature("a-small", BEAR), creature("a-big", BEAR, plus=3)], life=20)
    chosen = NetPlannerAgent._declare(decision, "Bear", "Drake", {"Bear", "Drake"})
    assert chosen is not None and chosen.id == "b-enough>a-big"


def test_the_size_the_engine_shows_ranks_the_attackers_the_net_cannot_name() -> None:
    stats = {"a1": {"currentPower": 4, "currentToughness": 4}, "a2": {"currentPower": 3, "currentToughness": 3}}
    decision = attacked([creature("b", BEAR)], [creature("a2", DRAKE), creature("a1", BEAR)], life=20, stats=stats)
    chosen = NetPlannerAgent._declare(decision, None, "Bear", set())
    assert chosen is not None and chosen.id == "b>a1"


def test_the_first_blocks_read_put_two_blockers_on_two_attackers_of_a_name() -> None:
    decision = attacked([creature("b1", DRAKE), creature("b2", DRAKE)], [creature("a1", BEAR), creature("a2", BEAR)], life=20)
    net = build_petri_net([DRAKE] * 20, [BEAR] * 20)
    marking = marking_from_decision(net, {"playerId": "me", "observation": decision.game.raw})
    seat = AndOrSearch(net, "opponent")
    sets = seat._natural_block_sets(marking, NO_LANDMARKS, seat._blocks)
    assert any(len(steps) == 2 and not any("#help" in s.transition for s in steps) for steps, _ in sets)


@pytest.mark.parametrize(("room", "same"), [(0, False), (1, True)])
def test_a_net_cut_to_its_size_is_made_again_for_the_cards_shown(room: int, same: bool) -> None:
    """The assumed deck did not fit in the net: a card of it that shows up must enter the net, not stay unnamed."""
    planner: Any = TurnTreeAgent(Quiet()).planner
    deck = deck_list("theirs", [], counted=True)
    deck.cards = [BEAR, DRAKE]
    planner.assumed = [deck]
    planner._limits[("theirs",)] = room
    decision = attacked([], [creature("a1", BEAR)], life=20)
    empty = attacked([], [], life=20)
    before, _, _ = planner._listed(empty.game.raw, "me")
    after, _, _ = planner._listed(decision.game.raw, "me")
    assert (before == after) == same
    assert planner._place[id(BEAR)] == 0 and planner._place[id(DRAKE)] == 1
