"""Suspend (CR 702.62): exiled with time counters, one fewer at each upkeep, then cast without paying (rules as compiled)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)
from deepdeck_examples.effect_graph.petri_net import PetriNet
from deepdeck_examples.effect_graph.proof_search import AndOrSearch
from deepdeck_examples.effect_graph.turn_tree import TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "suspend_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS["Mountain"] = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
DECK = [CARDS[n] for n in CARDS for _ in range(4)]
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])
Marking = dict[str, float]


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net(DECK, DECK)


def start(net: PetriNet, side: str, name: str, step: str = "main1", **more: float) -> Marking:
    return net.settle(initial_marking(net, active=side, step=step, life=20) | {
        f"hand:{side}": 1.0, f"hand:{side}:{name}": 1.0, f"mana:{side}": 9.0,
        **{f"mana:{side}:{c}": 9.0 for c in "RBG"}} | more)


def fire(net: PetriNet, marking: Marking, move: str) -> Marking:
    return net.settle(net.fire(marking, move))


def upkeep(net: PetriNet, side: str, marking: Marking) -> Marking:
    phases = {p: 0.0 for p in marking if p.startswith("phase:")}
    there = net.settle(initial_marking(net, active=side, step="untap", life=20))
    ready = {**marking, **phases, **{p: v for p, v in there.items() if p.startswith(("phase:", "window:"))}}
    ready |= {p: 0.0 for p in marking if p.startswith("window:") and p not in there}
    return fire(net, ready, f"pass:{side}:untap")


def enabled(net: PetriNet, marking: Marking) -> set[str]:
    return {t.id for t in net.enabled_transitions(marking)}


@SIDES
@pytest.mark.parametrize(("name", "counters", "paid"), [("Rift Bolt", 1, 1), ("Profane Tutor", 2, 2), ("Lotus Bloom", 3, 0)])
def test_it_is_exiled_with_its_time_counters(net: PetriNet, name: str, counters: int, paid: int, side: str) -> None:
    before = start(net, side, name)
    after = fire(net, before, f"suspend:{side}:{name}")
    assert after[f"suspended:{side}:{name}:{counters}"] == 1 and after[f"exile:{side}"] == before.get(f"exile:{side}", 0) + 1
    assert before[f"mana:{side}"] - after[f"mana:{side}"] == paid and not after.get(f"hand:{side}:{name}")
    assert not after.get(f"storm:{side}")  # no spell is cast


@SIDES
def test_a_card_with_no_mana_cost_has_no_other_way(net: PetriNet, side: str) -> None:
    moves = {t for t in enabled(net, start(net, side, "Lotus Bloom")) if net.transitions[t].card == "Lotus Bloom"}
    assert moves == {f"suspend:{side}:Lotus Bloom"}
    assert "keyword:suspend" not in net.unclassified


@SIDES
def test_the_last_counter_casts_it_for_free(net: PetriNet, side: str) -> None:
    marking = fire(net, start(net, side, "Lotus Bloom"), f"suspend:{side}:Lotus Bloom")
    for left in (2, 1):
        marking = upkeep(net, side, marking)
        assert marking[f"suspended:{side}:Lotus Bloom:{left}"] == 1
    marking = upkeep(net, side, marking)
    assert f"pass:{side}:upkeep" not in enabled(net, marking)  # it is cast or left before anything else
    cast = fire(net, marking, f"cast:{side}:Lotus Bloom@given")
    assert cast[f"bf:{side}:Lotus Bloom"] == 1 and cast[f"storm:{side}"] == 1 and not cast.get(f"exile:{side}")
    left_there = fire(net, marking, f"leave:given:{side}:Lotus Bloom")
    assert left_there[f"exile:{side}"] == 1 and f"pass:{side}:upkeep" in enabled(net, left_there)


@SIDES
def test_the_other_player_s_upkeep_takes_no_counter(net: PetriNet, side: str) -> None:
    other = "opponent" if side == "me" else "me"
    marking = fire(net, start(net, side, "Rift Bolt"), f"suspend:{side}:Rift Bolt")
    assert upkeep(net, other, marking)[f"suspended:{side}:Rift Bolt:1"] == 1


@SIDES
def test_two_copies_are_cast_one_after_the_other(net: PetriNet, side: str) -> None:
    other = "opponent" if side == "me" else "me"
    marking = upkeep(net, side, start(net, side, "Rift Bolt", **{f"suspended:{side}:Rift Bolt:1": 2.0, f"exile:{side}": 2.0}))
    lost = marking.get(f"lifeLost:{other}", 0)
    for _ in range(2):
        bolt = next(t for t in sorted(enabled(net, marking)) if t.startswith(f"cast:{side}:Rift Bolt@given") and any(
            p == f"lifeLost:{other}" for p, _ in net.transitions[t].outputs))
        marking = fire(net, marking, bolt)
    assert marking[f"lifeLost:{other}"] - lost == 6 and not marking.get(f"exile:{side}")


@SIDES
def test_a_creature_comes_with_haste(net: PetriNet, side: str) -> None:
    marking = upkeep(net, side, start(net, side, "Rift Bolt", **{f"suspended:{side}:Durkwood Baloth:1": 1.0, f"exile:{side}": 1.0}))
    cast = fire(net, marking, f"cast:{side}:Durkwood Baloth@givenReady")
    assert cast[f"bf:{side}:Durkwood Baloth"] == 1 and not cast.get(f"new:{side}:Durkwood Baloth")


@SIDES
def test_only_when_the_card_could_be_cast(net: PetriNet, side: str) -> None:
    other = "opponent" if side == "me" else "me"
    move = f"suspend:{side}:Rift Bolt"
    assert move in enabled(net, start(net, side, "Rift Bolt"))
    assert move not in enabled(net, start(net, side, "Rift Bolt", step="upkeep"))
    spent = start(net, side, "Rift Bolt", **{f"bf:{side}:Rule of Law": 1.0, f"perms:{side}": 1.0})
    assert move in enabled(net, spent)
    spent = fire(net, spent | {f"hand:{side}": 2.0, f"hand:{side}:Lightning Bolt": 1.0}, next(
        t for t in sorted(enabled(net, spent | {f"hand:{side}": 2.0, f"hand:{side}:Lightning Bolt": 1.0}))
        if t.startswith(f"cast:{side}:Lightning Bolt")))
    assert move not in enabled(net, spent)
    # cast from exile: Drannith Magistrate stops it, and the card stays there
    marking = upkeep(net, side, start(net, side, "Lotus Bloom", **{
        f"suspended:{side}:Lotus Bloom:1": 1.0, f"exile:{side}": 1.0, f"bf:{other}:Drannith Magistrate": 1.0}))
    assert {t for t in enabled(net, marking) if ":Lotus Bloom" in t and "suspend:" not in t} == {f"leave:given:{side}:Lotus Bloom"}


@SIDES
def test_a_position_shows_the_counters_left(net: PetriNet, side: str) -> None:
    def player(who: str) -> dict[str, Any]:
        card = {"instanceId": f"{who}:1", "definition": {"name": "Lotus Bloom"}, "counters": {"time": 2}, "flags": {"suspended": True}}
        other = {"instanceId": f"{who}:2", "definition": {"name": "Lotus Bloom"}, "counters": {}, "flags": {}}
        return {"id": who, "life": 20, "hand": [], "library": [], "graveyard": [], "battlefield": [],
                "exile": [card, other] if (who == "p1") == (side == "me") else []}

    marking = marking_from_decision(net, {"playerId": "p1", "observation": {
        "players": [player("p1"), player("p2")], "activePlayerId": "p1", "step": "precombatMain", "turnNumber": 3}})
    assert marking[f"suspended:{side}:Lotus Bloom:2"] == 1 and marking[f"exile:{side}"] == 2


def test_it_is_a_choice_of_its_player(net: PetriNet) -> None:
    moves = Mover(net, "me", relevant=None, own_turn_moves=True, likely_only=True).moves(start(net, "me", "Profane Tutor"))
    assert "suspend:me:Profane Tutor" in {steps[-1].transition for steps, _ in moves}


@SIDES
def test_a_turn_played_out_casts_it_in_the_upkeep(net: PetriNet, side: str) -> None:
    other = "opponent" if side == "me" else "me"
    marking = net.settle(initial_marking(net, active=side, step="untap", life=20) | {
        f"suspended:{side}:Rift Bolt:1": 1.0, f"exile:{side}": 1.0, f"lifeLost:{other}": 17.0,
        **{f"lib:{q}": 20.0 for q in ("me", "opponent")}, **{f"lib:{q}:Mountain": 20.0 for q in ("me", "opponent")}})
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), DECK, DECK)
    tree.compte(marking)
    tree.root, tree.base = marking, tree.anonymes(marking)
    after = tree.tour(side, marking, marking, {q: ["Mountain"] * 20 for q in ("me", "opponent")})
    assert after[f"lifeLost:{other}"] == 20
