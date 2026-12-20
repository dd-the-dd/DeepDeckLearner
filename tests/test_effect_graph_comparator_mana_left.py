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


def test_the_walk_reaches_a_mana_ability_used_alone() -> None:
    from deepdeck_examples.effect_graph.comparator import reach
    from deepdeck_examples.effect_graph.petri import initial_marking

    elf = {**DUAL, "name": "Elf", "typeLine": "Creature — Elf", "power": "1", "toughness": "1",
           "rules": [{**DUAL["rules"][0], "effects": [{**DUAL["rules"][0]["effects"][0], "mana": "{G}"}]}]}
    net = build_petri_net([elf] * 10 + [ISLAND] * 10, [ISLAND] * 20)
    start = initial_marking(net, active="me", step="main1")
    start.update({"bf:me:Elf": 1, "creatures:me": 1, "perms:me": 1})
    tap = next(t for t in net.transitions.values() if t.kind == "mana" and t.card == "Elf")
    target = view(net, net.settle(net.fire(net.settle(start), tap)))
    assert view(net, net.settle(start)) != target  # the tapped creature shows
    found = reach(net, start, target)
    assert found.found and found.path == [tap.id]  # tapped with nothing to pay for
