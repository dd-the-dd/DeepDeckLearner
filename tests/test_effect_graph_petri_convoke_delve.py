"""What pays for a spell with convoke or delve: hybrid symbols by a creature of either colour (Merrow Skyswimmer), delve with
a cost reducer (Treasure Cruise beside Goblin Electromancer), and both when no mana may be spent (Hogaak); rules as compiled."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet, Transition

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "convoke_delve_ir.json").read_text(encoding="utf-8"))["cards"]
HOGAAK, SKYSWIMMER, SUPPLIER, WALL, CRUISE, ELECTROMANCER = (
    "Hogaak, Arisen Necropolis", "Merrow Skyswimmer", "Stitcher's Supplier", "Wall of Roots", "Treasure Cruise", "Goblin Electromancer")
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


def _land(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Basic Land — {name}", "manaCost": "", "rules": []}


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [c for c in (*CARDS.values(), _land("Swamp"), _land("Island")) for _ in range(4)]
    return build_petri_net(deck, deck)


def position(net: PetriNet, side: str, hand: str, grave: int = 0, **board: int) -> dict[str, float]:
    cards = {n.replace("_", " ").replace("Stitchers", "Stitcher's"): float(k) for n, k in board.items()}
    lands = sum(k for n, k in cards.items() if n in {"Swamp", "Island"})
    return net.settle(initial_marking(net, active=side, step="main1", life=20) | {f"bf:{side}:{n}": k for n, k in cards.items()} | {
        f"creatures:{side}": sum(cards.values()) - lands, f"lands:{side}": lands, f"perms:{side}": sum(cards.values()),
        f"hand:{side}": 1.0, f"hand:{side}:{hand}": 1.0, f"gy:{side}": float(grave)})


def ways(net: PetriNet, marking: dict[str, float], side: str, card: str) -> list[tuple[Transition, list[str]]]:
    """The casts of `card` that can be paid, each with the taps that pay for it."""
    mover = Mover(net, side, relevant=None, own_turn_moves=True)
    found = [(t, mover.with_mana(marking, t)) for t in net.transitions.values() if t.kind == "cast" and t.side == side and t.card == card]
    assert all(mover.can_pay(marking, t) == (steps is not None) for t, steps in found)
    return [(t, [s.transition for s in steps]) for t, steps in found if steps is not None]


@SIDES
@pytest.mark.parametrize(("grave", "creatures", "may"), [(5, 2, True), (4, 3, True), (3, 3, False), (5, 1, False), (7, 1, False)])
def test_no_mana_pays_for_it(net: PetriNet, side: str, grave: int, creatures: int, may: bool) -> None:
    # {5}{B/G}{B/G}: seven to pay, cards of the graveyard for the {5} only
    found = ways(net, position(net, side, HOGAAK, grave, Stitchers_Supplier=creatures, Swamp=4), side, HOGAAK)
    assert bool(found) == may
    for t, taps in found:
        assert taps and all(tap.startswith("convoke:") for tap in taps)
        assert len(taps) + t.provenance.get("delve", 0) == 7


@SIDES
def test_seven_creatures_pay_all_of_it(net: PetriNet, side: str) -> None:
    marking = position(net, side, HOGAAK, 0, Stitchers_Supplier=4, Wall_of_Roots=3)
    found = ways(net, marking, side, HOGAAK)
    assert found and all(len(taps) == 7 for _, taps in found)


@SIDES
@pytest.mark.parametrize("creature", ["Stitchers_Supplier", "Wall_of_Roots"])
def test_either_colour_pays_a_hybrid_symbol(net: PetriNet, side: str, creature: str) -> None:
    assert ways(net, position(net, side, HOGAAK, 5, **{creature: 2}), side, HOGAAK)


@SIDES
def test_one_of_each_colour(net: PetriNet, side: str) -> None:
    found = ways(net, position(net, side, HOGAAK, 5, Stitchers_Supplier=1, Wall_of_Roots=1), side, HOGAAK)
    assert found and all(len(taps) == 2 for _, taps in found)


@SIDES
def test_a_creature_of_neither_colour_pays_the_generic_part_only(net: PetriNet, side: str) -> None:
    assert not ways(net, position(net, side, HOGAAK, 5, Murktide_Regent=2), side, HOGAAK)
    assert ways(net, position(net, side, HOGAAK, 4, Murktide_Regent=1, Wall_of_Roots=2), side, HOGAAK)


@SIDES
def test_the_payment_is_gone_after_the_cast(net: PetriNet, side: str) -> None:
    marking = position(net, side, HOGAAK, 5, Stitchers_Supplier=1, Wall_of_Roots=1)
    t, taps = ways(net, marking, side, HOGAAK)[0]
    for tap in taps:
        marking = net.fire(marking, tap)
    after = net.fire(marking, t)
    assert after[f"creatures:{side}"] == 3 and after[f"delveReq:{side}"] == 5
    assert not any(v for p, v in after.items() if p.startswith("cvk:"))


@SIDES
def test_a_hybrid_symbol_with_convoke_and_mana(net: PetriNet, side: str) -> None:
    # {3}{W/U}{W/U}: two blue creatures and three lands
    assert ways(net, position(net, side, SKYSWIMMER, 0, Murktide_Regent=2, Swamp=3), side, SKYSWIMMER)
    assert not ways(net, position(net, side, SKYSWIMMER, 0, Wall_of_Roots=2, Swamp=3), side, SKYSWIMMER)


@SIDES
@pytest.mark.parametrize(("electromancer", "grave", "islands", "may"), [
    (0, 7, 1, True), (0, 6, 1, False), (1, 6, 1, True), (1, 5, 1, False), (1, 5, 2, True)])
def test_a_reducer_and_delve_pay_together(net: PetriNet, side: str, electromancer: int, grave: int, islands: int, may: bool) -> None:
    # {7}{U}
    found = ways(net, position(net, side, CRUISE, grave, Goblin_Electromancer=electromancer, Island=islands), side, CRUISE)
    assert bool(found) == may


@SIDES
def test_no_more_cards_than_the_reducer_leaves(net: PetriNet, side: str) -> None:
    found = ways(net, position(net, side, CRUISE, 9, Goblin_Electromancer=2, Island=1), side, CRUISE)
    assert {t.provenance["delve"] for t, _ in found} == {5}


def test_nothing_of_these_costs_is_left_unread(net: PetriNet) -> None:
    assert not any(k.startswith(("delve:", "convoke:")) or "prohibitManaPayment" in k for k in net.unclassified)
