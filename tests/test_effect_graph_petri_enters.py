"""Entering the battlefield other than by a cast, and enter effects, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def creature(name: str, power: int, toughness: int, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Creature — {name}", "manaCost": "{R}", "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


BEAR = creature("Bear", 2, 2)
TYRANT = creature("Tyrant", 1, 1, {  # when this enters, target creature an opponent controls deals
    # damage equal to its power to that creature's controller
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"id": "target", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE,
                        "controller": {"kind": "opponentsOf", "player": CONTROLLER}}}]},
    "effects": [{"kind": "dealDamage", "source": {"kind": "chosenTarget", "id": "target"},
                 "amount": {"kind": "powerOf", "object": {"kind": "chosenTarget", "id": "target"}},
                 "recipient": {"kind": "controllerOf", "object": {"kind": "chosenTarget", "id": "target"}}}]})
KEEPER = creature("Keeper", 1, 1, {  # sacrifice this: return target creature card from your graveyard to the battlefield
    "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"id": "card", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "cards", "where": CREATURE, "zone": {"kind": "graveyard", "player": CONTROLLER}}}]},
    "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "card"},
                 "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}}]})


def test_a_target_creature_deals_damage_equal_to_its_power_to_its_controller() -> None:
    net = build_petri_net([TYRANT] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Bear": 1, "creatures:opponent": 1, "hand:me": 1, "hand:me:Tyrant": 1,
                    "mana:me": 1, "mana:me:R": 1, "boost:opponent:Bear": 1})
    marking = net.settle(net.fire(marking, "cast:me:Tyrant@Bear"))
    assert marking["lifeLost:opponent"] == 3 and not marking.get("lifeLost:me")  # the Bear stays, power 3
    assert marking["bf:opponent:Bear"] == 1


def test_a_creature_returned_from_the_graveyard_to_the_battlefield_has_its_enter_effect() -> None:
    net = build_petri_net([TYRANT] * 10 + [KEEPER] * 10, [BEAR] * 20)
    returned = [t for t in net.transitions.values() if t.id.startswith("act:me:Keeper") and "Tyrant" in t.id]
    # the move puts its enter trigger on the stack; the trigger chooses its target
    assert returned and all(("trig:me:Tyrant:enter0", 1.0) in [(p, w.value({})) for p, w in t.outputs]
                            for t in returned)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Keeper": 1, "creatures:me": 1, "perms:me": 1, "gy:me": 1, "gy:me:Tyrant": 1,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1})
    fired = next(t for t in returned if net.enabled(marking, t))
    marking = net.settle(net.fire(marking, fired))
    trigger = next(t for t in net.transitions.values() if t.id.startswith("trigger:me:Tyrant:enter0@Bear")
                   and t.provenance.get("target") == "Bear" and net.enabled(marking, t))
    marking = net.settle(net.fire(marking, trigger))
    assert marking["new:me:Tyrant"] == 1 and marking["lifeLost:opponent"] == 2
