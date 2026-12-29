""" "You may put a land card from your hand onto the battlefield": the rest of the effect happens without one; rules as compiled."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "may_put_from_hand_ir.json").read_text(encoding="utf-8"))["cards"]
FOREST = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
URO, SPIRAL = "Uro, Titan of Nature's Wrath", "Growth Spiral"
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [c for c in (*CARDS.values(), FOREST) for _ in range(4)]
    return build_petri_net(deck, deck)


def position(net: PetriNet, side: str, *hand: str) -> dict[str, float]:
    mana = {f"mana:{side}:{c}": 4.0 for c in "WUBRG"} | {f"mana:{side}": 20.0}
    return net.settle(initial_marking(net, active=side, step="main1", life=20) | mana | {
        f"hand:{side}": float(len(hand)), f"lib:{side}": 20.0} | {f"hand:{side}:{c}": 1.0 for c in hand})


def after_each_way(net: PetriNet, marking: dict[str, float], side: str, card: str) -> dict[str | None, dict[str, float]]:
    """What each cast of `card` leaves, by the card it puts from the hand."""
    return {t.provenance.get("picks"): net.settle(net.fire(marking, t)) for t in net.enabled_transitions(marking)
            if t.side == side and t.card == card and t.kind == "cast"}


@SIDES
@pytest.mark.parametrize("card", sorted(CARDS))
def test_it_is_cast_without_a_card_to_put(net: PetriNet, side: str, card: str) -> None:
    assert set(after_each_way(net, position(net, side, card), side, card)) == {None}


@SIDES
def test_the_card_is_drawn_without_a_land(net: PetriNet, side: str) -> None:
    after = after_each_way(net, position(net, side, SPIRAL), side, SPIRAL)[None]
    assert (after[f"drawReq:{side}"], after.get(f"lands:{side}", 0)) == (1, 0)


@SIDES
def test_a_titan_gives_its_life_without_a_land(net: PetriNet, side: str) -> None:
    after = after_each_way(net, position(net, side, URO), side, URO)[None]
    assert (after[f"lifeGained:{side}"], after[f"drawReq:{side}"]) == (3, 1)


@SIDES
def test_with_a_land_it_is_a_choice(net: PetriNet, side: str) -> None:
    ways = after_each_way(net, position(net, side, SPIRAL, "Forest"), side, SPIRAL)
    assert set(ways) == {"Forest", None}
    put, kept = ways["Forest"], ways[None]
    assert (put[f"lands:{side}"], put.get(f"hand:{side}:Forest", 0), put.get(f"hand:{side}", 0), put[f"drawReq:{side}"]) == (1, 0, 0, 1)
    assert (kept.get(f"lands:{side}", 0), kept[f"hand:{side}:Forest"], kept[f"hand:{side}"], kept[f"drawReq:{side}"]) == (0, 1, 1, 1)
