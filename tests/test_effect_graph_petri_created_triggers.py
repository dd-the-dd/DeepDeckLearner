"""A -1/-1 on each other creature, again for each creature that dies this turn: what dies between
two of these triggers, what enters after them; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
SHRINK = {"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
          "object": {"kind": "eachPermanent", "where": CREATURE, "excludeSource": True},
          "power": {"kind": "integer", "value": -1}, "toughness": {"kind": "integer", "value": -1}}


def _creature(name: str, size: int, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Elf", "manaCost": "{1}{B}", "power": str(size),
            "toughness": str(size), "rules": list(rules)}


def _trigger(event: dict[str, Any], *effects: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": event, "effects": list(effects)}


BLIGHT = _creature("Blight", 4, _trigger({"kind": "enterBattlefield", "object": SELF}, SHRINK, {
    "kind": "installCreatedTrigger", "duration": {"kind": "untilEndOfCurrentTurn"}, "oneShot": False,
    "controller": YOU, "event": {"kind": "permanentDied", "where": CREATURE}, "effects": [SHRINK]}))
MOURNER = _creature("Mourner", 1, _trigger(
    {"kind": "permanentDied", "object": SELF},
    {"kind": "gainLife", "player": YOU, "amount": {"kind": "countPermanents", "player": YOU, "where": CREATURE}}))
BEAR = _creature("Bear", 2)


def _net() -> Any:
    return build_petri_net([BLIGHT] * 7 + [MOURNER] * 7 + [BEAR] * 6, [BEAR] * 20)


def test_a_creature_with_no_toughness_dies_before_the_next_trigger_resolves() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "toughEot:me:Bear": -2, "creatures:me": 1, "perms:me": 1,
                    "trig:me:Mourner:0": 1})
    after = net.settle(marking)
    assert after.get("bf:me:Bear", 0) == 0 and after.get("trig:me:Mourner:0", 0) == 0
    assert after.get("lifeGained:me", 0) == 0  # it counts the creatures left as it resolves


def test_a_creature_entering_later_does_not_have_the_earlier_malus() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "bf:me:Mourner": 1, "creatures:me": 2, "perms:me": 2,
                    "trig:me:Blight:0:installed0": 1})
    after = net.settle(marking)
    assert after["bf:me:Bear"] == 1 and after["toughEot:me:Bear"] == -1  # it was there
    assert after["gy:me:Mourner"] == 1 and after.get("toughEot:me:Mourner", 0) == 0
    after.update({"new:me:Mourner": 1, "creatures:me": 2, "perms:me": 2})  # it comes back
    assert net.settle(after)["new:me:Mourner"] == 1
