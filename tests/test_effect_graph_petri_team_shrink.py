"""-1/-1 until end of turn on each creature of a filter (each nonwhite creature, both sides):
each kind it accepts shrinks, and one left with no toughness dies; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
LIGHT: dict[str, Any] = {
    "name": "Light", "typeLine": "Instant", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [{
        "kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
        "power": {"kind": "integer", "value": -1}, "toughness": {"kind": "integer", "value": -1},
        "object": {"kind": "eachPermanent", "where": {"kind": "and", "operands": [
            {"kind": "not", "operand": {"kind": "colorContains", "value": "White"}},
            {"kind": "cardTypeContains", "value": "Creature"}]}}}]}],
}


def creature(name: str, cost: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": cost, "power": str(power),
            "toughness": str(toughness), "rules": []}


IMP, OGRE, KNIGHT = creature("Imp", "{1}{R}", 2, 1), creature("Ogre", "{2}{R}", 3, 3), creature("Knight", "{1}{W}", 2, 1)


def test_each_nonwhite_creature_shrinks_and_one_left_with_no_toughness_dies() -> None:
    net = build_petri_net([LIGHT] * 6 + [IMP] * 7 + [KNIGHT] * 7, [IMP] * 10 + [OGRE] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Light": 1, "mana:me": 1, "mana:me:W": 1, "perms:me": 2, "creatures:me": 2,
                    "bf:me:Imp": 1, "bf:me:Knight": 1, "perms:opponent": 2, "creatures:opponent": 2,
                    "bf:opponent:Imp": 1, "bf:opponent:Ogre": 1})
    marking = net.settle(net.fire(marking, "cast:me:Light"))
    assert marking.get("bf:me:Imp", 0) == 0 and marking["gy:me:Imp"] == 1  # mine too
    assert marking.get("bf:opponent:Imp", 0) == 0 and marking["gy:opponent:Imp"] == 1
    assert marking["bf:opponent:Ogre"] == 1 and marking["toughEot:opponent:Ogre"] == -1  # 2 left
    assert marking["bf:me:Knight"] == 1 and marking.get("toughEot:me:Knight", 0) == 0  # white
