"""A destruction of many permanents that happens under a condition only; rules as compiled, for both players."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "sweep_condition_ir.json").read_text(encoding="utf-8"))["cards"]
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{G}", "power": "4", "toughness": "4", "rules": []}
RUNE = {"name": "Rune", "typeLine": "Enchantment", "manaCost": "{G}", "rules": []}
LAND = {"name": "Plains", "typeLine": "Basic Land — Plains", "rules": []}
SIDES = ["me", "opponent"]


def other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def position(side: str, card: str, **more: float) -> tuple[PetriNet, dict[str, float]]:
    """`side` with the card in hand and mana, a creature and an enchantment on each side."""
    deck = [CARDS[card], BEAR, RUNE, LAND] * 4
    net = build_petri_net(deck, deck)
    marking = initial_marking(net, active=side, step="main1", life=20) | {f"mana:{side}:{c}": 5.0 for c in "WUBRG"} | {
        f"mana:{side}": 25.0, f"hand:{side}": 1.0, f"hand:{side}:{card}": 1.0}
    for q in SIDES:
        marking |= {f"bf:{q}:Bear": 1.0, f"bf:{q}:Rune": 1.0, f"creatures:{q}": 1.0, f"perms:{q}": 2.0}
        if f"enchantments:{q}" in net.places:
            marking[f"enchantments:{q}"] = 1.0
    return net, net.settle(marking | {k.replace("__", ":").replace("SIDE", side): v for k, v in more.items()})


def resolved(net: PetriNet, marking: dict[str, float], move: Any) -> dict[str, float]:
    after = net.settle(net.fire(marking, move))
    if any(p.startswith("held:") and v for p, v in after.items()):
        after = net.settle(net.fire(after, next(t for t in net.transitions.values() if t.id.endswith("~resolve") and net.enabled(after, t))))
    return after


def casts(net: PetriNet, marking: dict[str, float], side: str, card: str) -> list[Any]:
    return [t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.side == side and t.card == card]


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize(("gained", "before", "left"), [(0, 0, 1), (5, 5, 1), (1, 0, 0), (7, 5, 0)])
def test_all_creatures_only_once_life_was_gained_this_turn(side: str, gained: int, before: int, left: int) -> None:
    net, marking = position(side, "Withering Curse", lifeGained__SIDE=gained, gainedAtTurn__SIDE=before)
    moves = casts(net, marking, side, "Withering Curse")
    assert len(moves) == 1  # which of the two is no choice
    after = resolved(net, marking, moves[0])
    for q in SIDES:
        assert after.get(f"creatures:{q}", 0) == left == after.get(f"bf:{q}:Bear", 0)
        assert after.get(f"gy:{q}:Bear", 0) == 1 - left
        assert not left or after.get(f"toughEot:{q}:Bear") == -2  # else, -2/-2: a 4/4 stays


@pytest.mark.parametrize("side", SIDES)
def test_a_condition_on_x_is_known_as_the_spell_is_cast(side: str) -> None:
    net, marking = position(side, "Martial Coup")
    seen = set()
    for t in casts(net, marking, side, "Martial Coup"):
        x = float(t.provenance.get("x") or 0)
        after = resolved(net, marking, t)
        seen.add(x >= 5)
        assert after.get(f"creatures:{other(side)}", 0) == (0 if x >= 5 else 1), x
    assert seen == {True, False}


def test_a_condition_the_net_does_not_read_is_said_and_destroys_nothing() -> None:
    net, _ = position("me", "Boompile")  # a coin flip
    assert net.unclassified["destroyEach:condition:compare"]
    flips = [t for t in net.transitions.values() if t.card == "Boompile" and t.kind == "activate"]
    assert not any(place.startswith("bf:") and place.endswith(":Bear") for t in flips for place, _ in t.transfers)
