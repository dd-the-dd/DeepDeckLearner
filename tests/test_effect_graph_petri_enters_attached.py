"""An Equipment that enters attached to the creature its trigger brings (rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "enters_attached_ir.json").read_text(encoding="utf-8"))["cards"]
PLAINS = {"name": "Plains", "typeLine": "Basic Land — Plains", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{W}", "power": "2", "toughness": "2", "rules": []}
GERM = "Phyrexian Germ"


def position(*mine: str, hand: str, **places: float) -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([*(CARDS[n] for n in mine for _ in range(4)), *[BEAR] * 4, *[PLAINS] * 12], [PLAINS] * 20)
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking |= {"mana:me": 7, "mana:me:W": 7, "hand:me": 1, f"hand:me:{hand}": 1}
    return net, {**marking, **{k.replace("__", ":").replace("_", " "): v for k, v in places.items()}}


def cast(net: PetriNet, marking: dict[str, float], card: str) -> dict[str, float]:
    move = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.card == card)
    return net.settle(net.fire(marking, move))


@pytest.mark.parametrize(("name", "zone", "size"), [("Batterskull", "new", 4), ("Kaldra Compleat", "bf", 5)])
def test_the_germ_wears_it_and_lives(name: str, zone: str, size: int) -> None:
    net, marking = position(name, hand=name)
    after = cast(net, marking, name)
    worn = [p for p, v in after.items() if v and p.startswith(f"{zone}:me:{GERM}+")]  # (Kaldra gives haste: ready at once)
    assert worn and after[f"tough:me:{GERM}"] == size and after[f"carry:me:{name}:{GERM}"] == 1
    assert after["creatures:me"] == 1 and after["perms:me"] == 2 and not after.get("creaturesDied:me")
    assert not after.get(f"loose:me:{name}") and "entersAttached" not in net.unclassified


def test_the_germ_dies_when_the_equipment_moves_on() -> None:
    net, marking = position("Batterskull", hand="Batterskull")
    after = cast(net, marking, "Batterskull") | {"bf:me:Bear": 1, "creatures:me": 2, "perms:me": 3, "mana:me": 5, "mana:me:W": 5}
    after = net.settle(net.fire(after, "equip:me:Batterskull"))
    move = next(t for t in net.enabled_transitions(after) if t.kind == "attach" and t.provenance.get("attach") == "Bear")
    after = net.settle(net.fire(after, move))
    assert after["tough:me:Bear"] == 4 and after["creaturesDied:me"] == 1 and after["creatures:me"] == 1


def test_an_effect_that_puts_it_there_from_the_hand() -> None:
    net, marking = position("Batterskull", "Nahiri, the Lithomancer", hand="Batterskull")
    marking |= {"bf:me:Nahiri, the Lithomancer": 1, "loyalty:me:Nahiri, the Lithomancer": 3,
                "once:me:Nahiri, the Lithomancer": 1, "perms:me": 1}
    puts = [t for t in net.enabled_transitions(marking) if t.card == "Nahiri, the Lithomancer" and t.provenance.get("picks") == "Batterskull"]
    assert puts
    after = net.settle(net.fire(marking, puts[0]))
    assert after[f"tough:me:{GERM}"] == 4 and after["creatures:me"] == 1 and after[f"carry:me:Batterskull:{GERM}"] == 1


def test_the_card_it_returns_wears_it() -> None:
    net, marking = position("Pre-War Formalwear", hand="Pre-War Formalwear", gy__me=1, gy__me__Bear=1)
    after = cast(net, marking, "Pre-War Formalwear")
    assert after["carry:me:Pre-War Formalwear:Bear"] == 1 and after["tough:me:Bear"] == 2 and after["creatures:me"] == 1


def test_haste_from_an_equipment_readies_a_creature_that_just_came() -> None:
    net, _ = position("Lightning Greaves", hand="Lightning Greaves")
    move = net.transitions["attach:me:Lightning Greaves:loose>Bear@new"]
    assert any(p.startswith("bf:me:Bear") for p, _ in move.outputs) and not any(p.startswith("new:") for p, _ in move.outputs)
