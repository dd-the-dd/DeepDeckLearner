"""A trigger on any creature entering, under anyone's control, whose effect is on that creature's
controller, read from hand-built Engine IR: a creature token made by a trigger read before the
listener, and a creature returned from exile, both fire it, and the damage goes to the player who
controls the creature that entered (CR 603.2)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
WATCHER: dict[str, Any] = {  # whenever another creature enters, 1 damage to that creature's controller
    "name": "Watcher", "typeLine": "Creature — Beast", "manaCost": "{2}{R}", "power": "3", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentEntered", "where": CREATURE, "anyController": True, "excludeSource": True},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                            "recipient": {"kind": "controllerOf", "object": {"kind": "triggeringPermanent"}}}]}],
}
MUSTER: dict[str, Any] = {  # at the beginning of your upkeep, create a 1/1 creature token
    "name": "Muster", "typeLine": "Enchantment", "manaCost": "{1}{W}",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "stepBegan", "step": "upkeep", "player": YOU},
               "effects": [{"kind": "createTokens", "controller": YOU, "quantity": {"kind": "integer", "value": 1},
                            "token": {"types": ["Creature"], "subtypes": ["Soldier"], "colors": ["W"], "abilities": [],
                                      "power": {"kind": "integer", "value": 1},
                                      "toughness": {"kind": "integer", "value": 1}}}]}],
}
JAILER: dict[str, Any] = {  # when it enters, exile an opposing creature until it leaves
    "name": "Jailer", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE,
                                   "controller": {"kind": "opponentsOf", "player": YOU}}}]},
               "effects": [{"kind": "exilePermanent", "permanent": {"kind": "chosenTarget", "id": "targetPermanent"},
                            "until": {"kind": "sourceLeavesBattlefield"}}]}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}


def test_a_token_made_by_a_trigger_fires_it_and_hurts_its_controller() -> None:
    net = build_petri_net([MUSTER] * 10 + [JAILER] * 10, [WATCHER] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:me:Muster:0": 1, "bf:me:Muster": 1, "perms:me": 1,
                    "bf:opponent:Watcher": 1, "creatures:opponent": 1, "perms:opponent": 1})
    after = net.fire(marking, "trigger:me:Muster:0")
    assert after["creatures:me"] == 1
    assert after.get("trig:opponent:Watcher:0:me") == 1 and not after.get("trig:opponent:Watcher:0")
    hit = net.settle(net.fire(after, "trigger:opponent:Watcher:0:me"))
    assert hit["lifeLost:me"] == 1 and not hit.get("lifeLost:opponent")


def test_a_creature_returned_from_exile_fires_it_for_its_controller() -> None:
    net = build_petri_net([MUSTER] * 10 + [JAILER] * 10, [WATCHER] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"held:me:Jailer:opponent:Bear": 1, "exile:opponent": 1, "gy:me:Jailer": 1, "gy:me": 1,
                    "bf:opponent:Watcher": 1, "creatures:opponent": 1, "perms:opponent": 1})
    back = net.fire(marking, "until:me:Jailer:opponent:Bear")  # the Jailer is gone: the Bear returns
    assert back["new:opponent:Bear"] == 1 and back["trig:opponent:Watcher:0"] == 1
    assert not back.get("trig:opponent:Watcher:0:me")
    hit = net.settle(back)  # its only resolution, forced
    assert hit["lifeLost:opponent"] == 1 and not hit.get("lifeLost:me")
    assert net.settle(marking) == hit  # the return is urgent: it happens at once
    # its own cast: the opponent's creature entering under the opponent's control
    cast = net.transitions["cast:opponent:Bear"]
    assert any(p == "trig:opponent:Watcher:0" for p, _ in cast.outputs)
    assert not any(p == "trig:opponent:Watcher:0:me" for p, _ in cast.outputs)
