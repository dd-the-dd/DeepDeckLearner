"""A spell copied for each other creature of its caster's does all it does once per copy: "+2/+2, and
you get two energy counters" gives the energy again with each copy. Hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
TWO = {"kind": "integer", "value": 2}
MIRROR: dict[str, Any] = {
    "name": "Mirror", "typeLine": "Creature — Beast", "manaCost": "{3}{U}", "power": "3", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "spellCast", "anyPlayer": True, "where": {"kind": "cardTypeContains", "value": "Instant"},
                         "targets": {"only": True, "anyOf": [SELF]}},
               "effects": [{"kind": "copyStackItem", "object": {"kind": "triggeringStackObject"}, "controller": YOU,
                            "forEachOtherTarget": {"anyOf": [
                                {"kind": "permanents", "controller": YOU, "where": CREATURE}]}}]}]}
SURGE: dict[str, Any] = {
    "name": "Surge", "typeLine": "Instant", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": TARGET, "power": TWO, "toughness": TWO,
                            "duration": {"kind": "untilEndOfCurrentTurn"}},
                           {"kind": "addPlayerCounters", "counter": "energy", "count": 2, "player": YOU}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
ELK: dict[str, Any] = {"name": "Elk", "typeLine": "Creature — Elk", "manaCost": "{3}{G}", "power": "3",
                       "toughness": "3", "rules": []}


def _energy_after(target: str, **creatures: float) -> float:
    net = build_petri_net([SURGE] * 10 + [MIRROR] * 5 + [BEAR] * 5 + [ELK] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Surge": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1, "bf:opponent:Bear": 3,
                    "creatures:opponent": 3, "perms:opponent": 3,
                    "creatures:me": sum(creatures.values()), "perms:me": sum(creatures.values())})
    marking.update({f"bf:me:{kind}": n for kind, n in creatures.items()})
    move = next(t for t in net.transitions.values() if t.card == "Surge" and t.kind == "cast"
                and t.provenance.get("target") == target and t.provenance.get("targetKind", ("me",))[0] == "me"
                and net.enabled(marking, t))
    return net.settle(net.fire(marking, move)).get("counters:me", 0.0)


def test_the_energy_comes_once_per_copy_and_once_for_the_spell() -> None:
    assert _energy_after("Mirror", Mirror=1, Bear=1, Elk=2) == 2 * 4  # the spell, a Bear's copy, two Elks'


def test_another_creature_of_the_target_s_kind_has_a_copy_too() -> None:
    assert _energy_after("Mirror", Mirror=2) == 2 * 2


def test_no_copy_no_more_energy() -> None:
    assert _energy_after("Mirror", Mirror=1) == 2
    assert _energy_after("Elk", Elk=1, Bear=1) == 2
