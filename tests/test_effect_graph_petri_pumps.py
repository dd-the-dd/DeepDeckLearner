"""Pumps on many creatures at once in the Petri net, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Creature — {name}", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


BEAR, WALL, GOAT = creature("Bear", 2, 2), creature("Wall", 0, 4), creature("Goat", 0, 1)
RALLY_CRY: dict[str, Any] = {  # creatures you control get +2/+1 until end of turn
    "name": "Rally Cry", "typeLine": "Instant", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
        {"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
         "object": {"kind": "eachPermanent", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                    "where": {"kind": "cardTypeContains", "value": "Creature"}},
         "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 1}}]}],
}


def test_a_pump_on_each_creature_of_mine_lands_on_each_creature_there() -> None:
    net = build_petri_net([RALLY_CRY] * 10 + [BEAR] * 5 + [WALL] * 5 + [GOAT] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 2, "tapped:me:Wall": 1, "creatures:me": 3, "bf:opponent:Bear": 1,
                    "hand:me": 1, "hand:me:Rally Cry": 1, "mana:me": 1, "mana:me:W": 1})
    marking = net.settle(net.fire(marking, "cast:me:Rally Cry"))
    assert marking["boostEot:me:Bear"] == 2 and marking["toughEot:me:Bear"] == 1  # each Bear: one kind
    assert marking["boostEot:me:Wall"] == 2 and not marking.get("boostEot:me:Goat")  # no Goat there
    assert not marking.get("boostEot:opponent:Bear") and not marking.get("powerEot:me")
