"""The comparator's mana left counts an untapped land as the mana it makes: a land that adds two
mana is worth two, so untapping it differs from untapping a basic land; hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
DUAL: dict[str, Any] = {  # {T}: add {U}{R}
    "name": "Dual", "typeLine": "Land", "manaCost": "",
    "rules": [{"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
               "effects": [{"kind": "addMana", "mana": "{U}{R}", "player": {"kind": "controllerOf", "object": SELF}}]}],
}
ISLAND: dict[str, Any] = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}


def test_an_untapped_land_counts_the_mana_it_makes() -> None:
    net = build_petri_net([DUAL] * 10 + [ISLAND] * 10, [ISLAND] * 20)
    dual_up = view(net, {"lands:me": 2, "bf:me:Dual": 1, "tapped:me:Island": 1})
    island_up = view(net, {"lands:me": 2, "tapped:me:Dual": 1, "bf:me:Island": 1})
    assert dual_up["manaLeft:me"] == 2 and island_up["manaLeft:me"] == 1
    tapped = view(net, {"lands:me": 2, "tapped:me:Dual": 1, "tapped:me:Island": 1, "mana:me": 2})
    assert tapped["manaLeft:me"] == 2  # its two mana in the pool
