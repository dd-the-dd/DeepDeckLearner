"""What an escape exiles from the graveyard: N other cards (Phlage), or cards with four card types among them (Nethergoyf);
rules as compiled."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet, Transition

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "escape_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS["Swamp"] = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
GOYF, PHLAGE, PUSH, SEIZE, BAUBLE, VAULT = (
    "Nethergoyf", "Phlage, Titan of Fire's Fury", "Fatal Push", "Thoughtseize", "Mishra's Bauble", "Vault of Whispers")
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [c for c in CARDS.values() for _ in range(4)]
    return build_petri_net(deck, deck)


def position(net: PetriNet, side: str, *grave: str) -> dict[str, float]:
    mana = {f"mana:{side}:{c}": 4.0 for c in "WUBRG"} | {f"mana:{side}": 20.0}
    return net.settle(initial_marking(net, active=side, step="main1", life=20) | mana | {f"gy:{side}": float(len(grave))} | {
        f"gy:{side}:{c}": float(n) for c, n in Counter(grave).items()})


def escapes(net: PetriNet, marking: dict[str, float], side: str, card: str) -> list[Transition]:
    return [t for t in net.enabled_transitions(marking) if t.side == side and t.card == card and "@escape" in t.id]


def exile_all(net: PetriNet, marking: dict[str, float], side: str, first: str = "") -> dict[str, float]:
    """Each card asked exiled, `first` when it may be."""
    while any(v and p.startswith(f"delveReq:{side}") for p, v in marking.items()):
        ways = [t for t in net.enabled_transitions(marking) if t.kind == "delve" and t.side == side]
        marking = net.settle(net.fire(marking, next((t for t in ways if t.card == first), ways[0])))
    return marking


@SIDES
@pytest.mark.parametrize(("others", "may"), [
    (["Swamp", PUSH, SEIZE, BAUBLE], True), (["Swamp", PUSH, SEIZE, PHLAGE], True), (["Swamp", PUSH, SEIZE], False),
    (["Swamp", "Swamp", PUSH, PUSH, SEIZE, SEIZE], False), ([PUSH, SEIZE, VAULT], True), ([], False)])
def test_four_card_types_among_the_others(net: PetriNet, side: str, others: list[str], may: bool) -> None:
    assert bool(escapes(net, position(net, side, GOYF, *others), side, GOYF)) == may


@SIDES
def test_a_second_copy_is_a_creature_card_of_its_own(net: PetriNet, side: str) -> None:
    assert escapes(net, position(net, side, GOYF, GOYF, "Swamp", PUSH, SEIZE), side, GOYF)


@SIDES
def test_the_cards_leave_the_graveyard(net: PetriNet, side: str) -> None:
    marking = position(net, side, GOYF, "Swamp", PUSH, SEIZE, BAUBLE, BAUBLE)
    after = exile_all(net, net.settle(net.fire(marking, escapes(net, marking, side, GOYF)[0])), side)
    assert after[f"creatures:{side}"] == 1 and after[f"gy:{side}"] == 1
    assert after[f"gy:{side}:{BAUBLE}"] == 1 and not any(after.get(f"gy:{side}:{c}") for c in ("Swamp", PUSH, SEIZE, GOYF))


@SIDES
def test_a_card_of_two_types_counts_for_both(net: PetriNet, side: str) -> None:
    marking = position(net, side, GOYF, VAULT, PUSH, SEIZE)
    after = exile_all(net, net.settle(net.fire(marking, escapes(net, marking, side, GOYF)[0])), side)
    assert not after.get(f"gy:{side}") and after[f"creatures:{side}"] == 1


@SIDES
def test_five_others_for_a_titan_and_my_choice_of_them(net: PetriNet, side: str) -> None:
    assert not escapes(net, position(net, side, PHLAGE, *["Swamp"] * 4), side, PHLAGE)
    marking = position(net, side, PHLAGE, *["Swamp"] * 4, PUSH, GOYF)
    cast = net.settle(net.fire(marking, escapes(net, marking, side, PHLAGE)[0]))
    after = exile_all(net, cast, side, "Swamp" if side == "me" else "")
    assert after[f"gy:{side}"] == 1 and after[f"creatures:{side}"] == 1


def test_a_kept_card_can_be_kept(net: PetriNet) -> None:
    marking = position(net, "me", PHLAGE, *["Swamp"] * 5, GOYF)
    after = exile_all(net, net.settle(net.fire(marking, escapes(net, marking, "me", PHLAGE)[0])), "me", "Swamp")
    assert after["gy:me"] == 1 and after["gy:me:Nethergoyf"] == 1


@SIDES
def test_no_escape_twice_with_the_same_cards(net: PetriNet, side: str) -> None:
    marking = position(net, side, PHLAGE, PHLAGE, *["Swamp"] * 5)
    after = exile_all(net, net.settle(net.fire(marking, escapes(net, marking, side, PHLAGE)[0])), side, "Swamp")
    assert not escapes(net, after, side, PHLAGE)


def test_nothing_is_left_unread(net: PetriNet) -> None:
    assert not any(k.startswith("escape:") for k in net.unclassified)
