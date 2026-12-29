"""The life a player gained, or lost, this turn, as a number and as a condition; rules as compiled."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "life_this_turn_ir.json").read_text(encoding="utf-8"))["cards"]
WURM, ALCHEMIST, STRIKER = (
    "Voracious Wurm", "Accomplished Alchemist", "Thornfist Striker")
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [c for c in CARDS.values() if c["name"] not in {"Foolish Fate", "Rix Maadi Guildmage"} for _ in range(4)]
    bear = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{G}", "power": "4", "toughness": "4", "rules": []}
    return build_petri_net([*deck, bear], [*deck, bear])


def position(net: PetriNet, side: str, gained: float, before: float = 0, hand: str = "", **board: int) -> dict[str, float]:
    """`gained` life gained this turn, `before` of it earlier in the game."""
    pool = {f"mana:{side}:{c}": 4.0 for c in "WUBRG"} | {f"mana:{side}": 20.0}
    return net.settle(initial_marking(net, active=side, step="main1", life=20) | pool | {
        f"bf:{side}:{n.replace('_', ' ')}": float(k) for n, k in board.items()} | {
        f"creatures:{side}": float(sum(board.values())), f"perms:{side}": float(sum(board.values())),
        f"lifeGained:{side}": gained + before, f"gainedAtTurn:{side}": before,
        **({f"hand:{side}": 1.0, f"hand:{side}:{hand}": 1.0} if hand else {})})


def cast(net: PetriNet, marking: dict[str, float], side: str, card: str) -> dict[str, float]:
    move = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.side == side and t.card == card)
    after = net.settle(net.fire(marking, move))
    if any(p.startswith("held:") and v for p, v in after.items()):  # on the stack: nobody answers, it resolves
        after = net.settle(net.fire(after, next(t for t in net.transitions.values() if t.id.endswith("~resolve") and net.enabled(after, t))))
    return after


@SIDES
@pytest.mark.parametrize(("gained", "before", "lost"), [(0, 0, 0), (0, 5, 0), (1, 0, 3), (2, 5, 3)])
def test_an_effect_only_once_life_was_gained(side: str, gained: int, before: int, lost: int) -> None:
    # "destroy target creature. If you gained life this turn, that creature's controller loses 3 life"
    foe = "opponent" if side == "me" else "me"
    bear = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{G}", "power": "4", "toughness": "4", "rules": []}
    net = build_petri_net([CARDS["Foolish Fate"], bear] * 4, [CARDS["Foolish Fate"], bear] * 4)
    marking = position(net, side, gained, before, "Foolish Fate") | {f"bf:{foe}:Bear": 1.0, f"creatures:{foe}": 1.0, f"perms:{foe}": 1.0}
    after = cast(net, marking, side, "Foolish Fate")
    assert after.get(f"lifeLost:{foe}", 0) == lost


@SIDES
@pytest.mark.parametrize(("gained", "before"), [(3, 0), (2, 4), (0, 4)])
def test_a_creature_enters_with_the_life_gained(net: PetriNet, side: str, gained: int, before: int) -> None:
    after = cast(net, position(net, side, gained, before, WURM), side, WURM)
    assert after.get(f"boost:{side}:{WURM}", 0) == gained and after.get(f"tough:{side}:{WURM}", 0) == gained


@SIDES
@pytest.mark.parametrize(("gained", "before"), [(3, 0), (2, 4)])
def test_as_much_mana_as_life_gained(net: PetriNet, side: str, gained: int, before: int) -> None:
    marking = position(net, side, gained, before, Accomplished_Alchemist=1)
    made = [net.fire(marking, t)[f"mana:{side}"] - marking[f"mana:{side}"] for t in net.enabled_transitions(marking)
            if t.kind == "mana" and t.side == side and t.card == ALCHEMIST and t.provenance.get("ability") == 1]
    assert made and set(made) == {gained}


@SIDES
@pytest.mark.parametrize(("gained", "before", "more"), [(1, 0, 1), (0, 3, 0)])
def test_a_static_as_long_as_life_was_gained(net: PetriNet, side: str, gained: int, before: int, more: int) -> None:
    marking = position(net, side, gained, before, Thornfist_Striker=1)
    assert any(p.startswith(f"on:{side}:{STRIKER}") and v for p, v in marking.items()) == bool(more)


@SIDES
def test_the_count_starts_again_each_turn(net: PetriNet, side: str) -> None:
    marking = position(net, side, 3)
    turn = next(t for t in net.transitions.values() if t.kind == "pass" and any(p == f"gainedAtTurn:{side}" for p, _ in t.outputs))
    after = {**marking, **{p: 0.0 for p in turn.resets}}
    for place, weight in turn.outputs:
        after[place] = after.get(place, 0.0) + weight.value(marking)
    assert after[f"lifeGained:{side}"] - after[f"gainedAtTurn:{side}"] == 0


def test_nothing_of_it_is_left_unread(net: PetriNet) -> None:
    assert not any("lifeGained" in k or k in {"staticCondition:compare", "condition:compare"} for k in net.unclassified)
