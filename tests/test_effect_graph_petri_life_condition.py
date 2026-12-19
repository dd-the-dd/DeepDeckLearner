"""A static that applies only while a life condition holds, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF_BATTLEFIELD = {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}}
CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


HOPE: dict[str, Any] = {  # as long as you have at least 7 life more than your starting total, creatures you control get +2/+2
    "name": "Hope", "typeLine": "Enchantment", "manaCost": "{W}",
    "rules": [{"kind": "staticAbility", "activeWhile": SELF_BATTLEFIELD, "source": {"kind": "self"},
               "condition": {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 7},
                             "left": {"kind": "subtract", "left": {"kind": "lifeTotal", "player": CONTROLLER},
                                      "right": {"kind": "startingLifeTotal", "player": CONTROLLER}}},
               "modifiers": [{"kind": "modifyPowerToughness", "power": {"kind": "integer", "value": 2},
                              "toughness": {"kind": "integer", "value": 2},
                              "objects": {"kind": "permanents", "controller": CONTROLLER,
                                          "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}],
}


def test_a_static_with_a_life_condition_applies_only_while_it_holds() -> None:
    net = build_petri_net([HOPE] * 5 + [BEAR] * 5, [BEAR] * 20)
    cast = net.transitions["cast:me:Hope"]
    assert not any(place.startswith(("anthem:", "boost:")) for place, _ in cast.outputs)  # not on entering
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Hope": 1, "mana:me": 1, "mana:me:W": 1})
    marking = net.settle(net.fire(marking, cast))
    assert marking.get("boost:me:Bear", 0) == 0  # 20 life: no bonus
    marking = net.settle({**marking, "lifeGained:me": 7})
    assert marking["boost:me:Bear"] == 2 and marking["tough:me:Bear"] == 2  # 27: it holds
    marking = net.settle({**marking, "lifeLost:me": 1})
    assert marking.get("boost:me:Bear", 0) == 0  # 26: it no longer holds
