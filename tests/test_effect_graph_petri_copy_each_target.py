"""A creature's "whenever a player casts an instant or sorcery spell that targets only this
creature, that player copies it for each other creature that player controls, each copy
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


def test_a_steal_aimed_at_the_opponent_s_copies_onto_my_own_creatures_only() -> None:
    # the Engine aims each copy at a creature of the player who cast the spell: a change of
    # control aimed at the opponent's creature takes that one, and its copies leave my creatures mine
    net = build_petri_net([STEAL] * 10 + [ELK] * 10, [MIRROR] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Steal": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1,
                    "bf:me:Elk": 1, "creatures:me": 1, "perms:me": 1,
                    "bf:opponent:Mirror": 1, "bf:opponent:Bear": 1, "tapped:opponent:Bear": 1,
                    "creatures:opponent": 3, "perms:opponent": 3})
    move = next(t for t in net.transitions.values() if t.provenance.get("copiesForEach") and t.card == "Steal"
                and net.enabled(marking, t) and any(p == "bf:opponent:Mirror" for p, _ in t.inputs))
    assert not any(p.split(":", 1)[1].startswith("opponent:Bear") for p, _ in move.transfers)
    after = net.settle(net.fire(marking, move))
    stolen = sum(v for p, v in after.items() if p.split(":", 2)[:2] in (["bf", "me"], ["new", "me"], ["tapped", "me"])
                 and p.split(":", 2)[2].startswith("stolen:"))
    assert stolen == 1 and after.get("bf:me:Elk") == 1 and after.get("creatures:me") == 2
    assert after.get("creatures:opponent") == 2  # the Bears stay theirs
    assert after.get("bf:opponent:Bear") == 1 and after.get("tapped:opponent:Bear") == 1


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
    assert not after.get("boostEot:opponent:Bear")  # the copies are the caster's creatures


def test_two_creatures_with_such_a_trigger_each_get_the_other_s_copy() -> None:
    # a copy is not cast: aimed at the second creature with the trigger, it pumps it and sets off nothing
    echo = {**MIRROR, "name": "Echo"}
    net = build_petri_net([PUMP] * 10 + [MIRROR] * 5 + [echo] * 5 + [BEAR] * 5, [BEAR] * 20)
    for target in ("Mirror", "Echo"):
        marking = initial_marking(net, active="me", step="main1")
        marking.update({"hand:me:Pump": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1,
                        "bf:me:Mirror": 1, "bf:me:Echo": 1, "bf:me:Bear": 1, "creatures:me": 3, "perms:me": 3})
        move = next(t for t in net.transitions.values() if t.card == "Pump" and t.provenance.get("target") == target
                    and t.provenance.get("copiesForEach") and net.enabled(marking, t))
        after = net.settle(net.fire(marking, move))
        assert {k: after.get(f"boostEot:me:{k}") for k in ("Mirror", "Echo", "Bear")} == \
            {"Mirror": 2, "Echo": 2, "Bear": 2}, target
        assert not any(v > 0 and p.startswith("copy:") for p, v in after.items())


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
