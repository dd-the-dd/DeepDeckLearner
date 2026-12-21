"""A creature's "whenever a player casts an instant or sorcery spell that targets only this
creature, that player copies it for each other creature [its controller] controls, each copy
targeting one of them", read from hand-built Engine IR: a cast aimed at it does its effect on
each of them too."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
INSTANT_OR_SORCERY = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                                 {"kind": "cardTypeContains", "value": "Sorcery"}]}
MIRROR: dict[str, Any] = {
    "name": "Mirror", "typeLine": "Creature — Beast", "manaCost": "{3}{U}", "power": "3", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "spellCast", "player": {"kind": "anyPlayer"}, "where": INSTANT_OR_SORCERY,
                         "targets": {"only": True, "anyOf": [SELF]}},
               "effects": [{"kind": "copyStackItem", "object": {"kind": "triggeringSpell"},
                            "controller": {"kind": "eventPlayer"},
                            "forEachOtherTarget": {"anyOf": [
                                {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}]}}]}]}


def _targeted(name: str, effects: list[dict[str, Any]], cost: str = "{U}") -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": cost,
            "rules": [{"kind": "spellAbility", "source": SELF,
                       "declaration": {"kind": "castingDeclaration", "decisions": [
                           {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                            "candidates": {"kind": "permanents", "where": CREATURE}}]},
                       "effects": effects}]}


STEAL = _targeted("Steal", [{"kind": "gainControlPermanent", "permanent": TARGET, "controller": CONTROLLER}])
PUMP = _targeted("Pump", [{"kind": "modifyPowerToughness", "object": TARGET,
                           "duration": {"kind": "untilEndOfCurrentTurn"},
                           "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}])
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
ELK: dict[str, Any] = {"name": "Elk", "typeLine": "Creature — Elk", "manaCost": "{3}{G}", "power": "3",
                       "toughness": "3", "rules": []}


def test_a_steal_aimed_at_it_takes_every_creature_of_its_controller() -> None:
    net = build_petri_net([STEAL] * 20, [MIRROR] * 10 + [BEAR] * 10)
    cast = next(t for t in net.transitions.values() if t.card == "Steal" and t.provenance.get("copiesForEach"))
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Steal": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1,
                    "bf:opponent:Mirror": 1, "bf:opponent:Bear": 1, "tapped:opponent:Bear": 1,
                    "creatures:opponent": 3, "perms:opponent": 3})
    move = next(t for t in net.transitions.values() if t.provenance.get("copiesForEach") and t.card == "Steal"
                and net.enabled(marking, t) and any(p == "bf:opponent:Mirror" for p, _ in t.inputs))
    assert cast is not None
    after = net.settle(net.fire(marking, move))
    mine = sum(v for p, v in after.items() if p.split(":", 2)[:2] in (["bf", "me"], ["new", "me"], ["tapped", "me"])
               and p.split(":", 2)[2].startswith("stolen:"))
    assert mine == 3 and after.get("creatures:me") == 3
    assert not after.get("creatures:opponent") and not any(
        v for p, v in after.items() if p.split(":")[:2] in (["bf", "opponent"], ["tapped", "opponent"]))


def test_a_pump_aimed_at_my_own_lands_on_each_creature_i_control() -> None:
    net = build_petri_net([PUMP] * 10 + [MIRROR] * 5 + [BEAR] * 5 + [ELK] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Pump": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1,
                    "bf:me:Mirror": 1, "bf:me:Bear": 1, "tapped:me:Elk": 1, "creatures:me": 3, "perms:me": 3})
    move = next(t for t in net.transitions.values() if t.card == "Pump" and t.provenance.get("copiesForEach")
                and net.enabled(marking, t))
    after = net.settle(net.fire(marking, move))
    assert after.get("boostEot:me:Mirror") == 2 and after.get("boostEot:me:Bear") == 2
    assert after.get("boostEot:me:Elk") == 2 and after.get("toughEot:me:Elk") == 2
    assert not after.get("boostEot:opponent:Bear")  # the copies are its controller's creatures


def test_a_spell_cast_trigger_with_a_spell_filter_watches_only_those_spells() -> None:
    watcher = {"name": "Watcher", "typeLine": "Creature — Bird", "manaCost": "{1}{U}", "power": "1",
               "toughness": "1",
               "rules": [{"kind": "triggeredAbility", "source": SELF,
                          "event": {"kind": "spellCast", "player": CONTROLLER, "where": INSTANT_OR_SORCERY},
                          "effects": [{"kind": "gainLife", "player": CONTROLLER,
                                       "amount": {"kind": "integer", "value": 1}}]}]}
    net = build_petri_net([watcher] * 10 + [PUMP] * 5 + [BEAR] * 5, [BEAR] * 20)
    fed = {p for t in net.transitions.values() if t.kind == "cast" for p, _ in t.outputs if p.startswith("trig:me:Watcher")}
    assert fed
    assert all(not any(p.startswith("trig:me:Watcher") for p, _ in t.outputs)
               for t in net.transitions.values() if t.kind == "cast" and t.card in {"Bear", "Watcher"})
