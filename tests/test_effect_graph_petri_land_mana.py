"""A land tapped for mana that makes another one (Damping Sphere, Contamination, Ritual of Subdual; rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "land_mana_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS["Swamp"] = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
DECK = [c for n, c in CARDS.items() if n != "Harvest Mage" for _ in range(4)]
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net(DECK, DECK)


def made(net: PetriNet, side: str, source: str, *there: str, copies: int = 1) -> set[str]:
    """What one tap of `source` adds, each way, with these permanents of the other player in play."""
    other = "opponent" if side == "me" else "me"
    marking = initial_marking(net, active=side, step="main1", life=20) | {f"bf:{other}:{n}": 1.0 for n in there} | {
        f"bf:{side}:{source}": float(copies),
        f"lands:{side}": float(copies), f"perms:{side}": float(copies), f"perms:{other}": float(len(there))}
    out = set()
    for t in net.enabled_transitions(net.settle(marking)):
        if t.kind == "mana" and t.side == side and t.card == source:
            after = net.fire(net.settle(marking), t)
            mana = {p[-1]: int(v) for p, v in after.items() if p.startswith(f"mana:{side}:")}
            assert sum(mana.values()) == after[f"mana:{side}"]
            out.add("".join(c * n for c, n in sorted(mana.items())))
    return out


@SIDES
@pytest.mark.parametrize(("source", "free", "held"), [
    ("Ancient Tomb", {"CC"}, {"C"}), ("City of Traitors", {"CC"}, {"C"}), ("Crystal Vein", {"C", "CC"}, {"C"}),
    ("Underground Sea", {"U", "B"}, {"U", "B"}), ("Swamp", {"B"}, {"B"}), ("Sol Ring", {"CC"}, {"CC"})])
def test_two_or_more_from_a_land_become_one_colourless(net: PetriNet, source: str, free: set[str], held: set[str], side: str) -> None:
    assert made(net, side, source) == free
    assert made(net, side, source, "Damping Sphere") == held


@SIDES
@pytest.mark.parametrize("copies", [1, 2, 3])
def test_an_amount_counted_on_the_board(net: PetriNet, side: str, copies: int) -> None:
    assert made(net, side, "Cloudpost", copies=copies) == {"C" * copies}
    assert made(net, side, "Cloudpost", "Damping Sphere", copies=copies) == {"C"}


@SIDES
def test_every_land_makes_black_under_contamination(net: PetriNet, side: str) -> None:
    for source in ("Ancient Tomb", "Underground Sea", "Swamp"):
        assert made(net, side, source, "Contamination") == {"B"}
    assert made(net, side, "Sol Ring", "Contamination") == {"CC"}


@SIDES
def test_the_type_alone_changes_under_the_ritual(net: PetriNet, side: str) -> None:
    assert made(net, side, "Ancient Tomb", "Ritual of Subdual") == {"CC"} and made(net, side, "Swamp", "Ritual of Subdual") == {"C"}


@SIDES
def test_the_life_the_land_costs_is_still_lost(net: PetriNet, side: str) -> None:
    ways = [t for t in net.transitions.values() if t.kind == "mana" and t.side == side and t.card == "Ancient Tomb"]
    assert len(ways) > 1 and all(any(p == f"lifeLost:{side}" for p, _ in t.outputs) for t in ways)


def test_what_is_read_is_not_reported(net: PetriNet) -> None:
    assert "Damping Sphere" not in net.unread and "modifier:replaceLandManaType" not in net.unclassified
