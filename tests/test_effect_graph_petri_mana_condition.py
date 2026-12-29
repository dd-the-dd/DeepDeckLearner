"""A mana ability with a condition (rules as compiled), and a payment that leaves the card it pays for untapped."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "mana_condition_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS |= {n: {"name": n, "typeLine": f"Basic Land — {n}", "manaCost": "", "rules": []} for n in ("Swamp", "Island")}


def built(*mine: str, theirs: str = "Island") -> PetriNet:
    return build_petri_net([CARDS[n] for n in mine for _ in range(4)], [CARDS[theirs]] * 4)


def made(net: PetriNet, name: str, side: str = "me", active: str = "me", **places: float) -> set[str]:
    marking = net.settle(initial_marking(net, active=active, step="main1", life=20)
                         | {k.replace("__", ":").replace("_", " "): v for k, v in places.items()})
    return {o.rpartition(":")[2] for t in net.enabled_transitions(marking) if t.kind == "mana" and t.side == side and t.card == name
            for o, _ in t.outputs if o.startswith(f"mana:{side}:")}


@pytest.mark.parametrize(("side", "other"), [("me", "opponent"), ("opponent", "me")])
def test_three_artifacts_of_its_controller_and_not_the_other_s(side: str, other: str) -> None:
    net = build_petri_net([CARDS[n] for n in ("Mox Opal", "Lotus Petal")] * 4, [CARDS[n] for n in ("Mox Opal", "Lotus Petal")] * 4)
    there = {f"bf__{side}__Mox_Opal": 1.0, f"perms__{side}": 3.0}
    assert not made(net, "Mox Opal", side, **there, **{f"bf__{side}__Lotus_Petal": 1.0})
    assert not made(net, "Mox Opal", side, **there, **{f"bf__{side}__Lotus_Petal": 1.0, f"bf__{other}__Lotus_Petal": 4.0})
    assert made(net, "Mox Opal", side, **there, **{f"bf__{side}__Lotus_Petal": 2.0}) == set("WUBRG")


def test_one_ability_with_a_condition_and_one_without() -> None:
    net = built("Bleachbone Verge", "Swamp")
    assert made(net, "Bleachbone Verge", bf__me__Bleachbone_Verge=1) == {"B"}
    assert made(net, "Bleachbone Verge", bf__me__Bleachbone_Verge=1, bf__me__Swamp=1) == {"B", "W"}
    assert made(net, "Bleachbone Verge", bf__me__Bleachbone_Verge=1, tapped__me__Swamp=1) == {"B", "W"}


def test_only_when_it_is_not_its_controller_s_turn() -> None:
    net = built("Lavinia, Foil to Conspiracy")
    there = {"bf:me:Lavinia, Foil to Conspiracy": 1.0, "creatures:me": 1.0, "perms:me": 1.0}
    assert not made(net, "Lavinia, Foil to Conspiracy", active="me", **there)
    assert made(net, "Lavinia, Foil to Conspiracy", active="opponent", **there)


def test_a_condition_the_net_does_not_read_is_reported() -> None:
    assert built("Mirrex").unclassified["activationCondition:objectMatchesFilter"] == 1
    assert not any(k.startswith("activationCondition") for k in built("Mox Opal", "Bleachbone Verge", "Lavinia, Foil to Conspiracy").unclassified)


@pytest.mark.parametrize(("lands", "may"), [(1, False), (2, True)])
def test_a_land_does_not_pay_for_its_own_ability(lands: int, may: bool) -> None:
    """The Saga's own mana would come first (one colour only), and the Saga be tapped before its other ability taps it."""
    name = "Urza's Saga"
    net = built(name, "Swamp", "Island")
    marking = net.settle(initial_marking(net, active="me", step="main1", life=20) | {
        f"bf:me:{name}": 1, f"lore:me:{name}:2": 1, "bf:me:Swamp": lands, "lands:me": 1 + lands, "perms:me": 1 + lands})
    moves = Mover(net, "me", relevant=None, own_turn_moves=True, likely_only=True).moves(marking)
    paid = [steps for steps, _ in moves if net.transitions[steps[-1].transition].id == f"act:me:{name}:5"]
    assert bool(paid) is may
    assert all(net.transitions[s.transition].card == "Swamp" for steps in paid for s in steps[:-1])
