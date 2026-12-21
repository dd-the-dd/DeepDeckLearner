"""A creature's "whenever a player casts an instant or sorcery spell that targets only this
creature, that player copies it for each other creature that player controls, each copy
targeting one of them", read from hand-built Engine IR, for a spell whose effect is neither a
change of control nor a pump: each copy does the spell's own effect on its target, as the spell
does on one creature (damage marked, or lethal). The copies go to the caster's creatures, as the
Engine aims them."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
INSTANT_OR_SORCERY = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                                 {"kind": "cardTypeContains", "value": "Sorcery"}]}
MIRROR: dict[str, Any] = {
    "name": "Mirror", "typeLine": "Creature â€” Beast", "manaCost": "{4}{U}", "power": "4", "toughness": "4",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "spellCast", "player": {"kind": "anyPlayer"}, "where": INSTANT_OR_SORCERY,
                         "targets": {"only": True, "anyOf": [SELF]}},
               "effects": [{"kind": "copyStackItem", "object": {"kind": "triggeringSpell"},
                            "controller": {"kind": "eventPlayer"},
                            "forEachOtherTarget": {"anyOf": [
                                {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}]}}]}]}
BOLT: dict[str, Any] = {
    "name": "Bolt", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 2},
                            "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature â€” Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
ELK: dict[str, Any] = {"name": "Elk", "typeLine": "Creature â€” Elk", "manaCost": "{3}{G}", "power": "3",
                       "toughness": "3", "rules": []}


def _board() -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([BOLT] * 10 + [BEAR] * 5 + [ELK] * 5, [MIRROR] * 5 + [BEAR] * 5 + [ELK] * 5)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Bolt": 1, "hand:me": 1, "mana:me": 1, "mana:me:R": 1,
                    "bf:me:Bear": 1, "bf:me:Elk": 1, "creatures:me": 2, "perms:me": 2,
                    "bf:opponent:Mirror": 1, "bf:opponent:Bear": 1, "bf:opponent:Elk": 1,
                    "creatures:opponent": 3, "perms:opponent": 3})
    return net, marking


def _cast_at(net: PetriNet, marking: dict[str, float], kind: str) -> dict[str, float]:
    move = next(t for t in net.transitions.values() if t.card == "Bolt" and t.kind == "cast"
                and t.provenance.get("target") == kind and net.enabled(marking, t)
                and any(p == f"bf:opponent:{kind}" for p, _ in (*t.inputs, *t.reads)))
    return net.resolve_held(net.fire(marking, move))


def test_a_burn_aimed_at_it_deals_its_damage_to_each_other_creature_of_the_caster() -> None:
    net, marking = _board()
    assert not net.unclassified.get("copyForEach:dealDamage")
    after = _cast_at(net, marking, "Mirror")
    assert after.get("dmg:opponent:Mirror") == 2 and after.get("bf:opponent:Mirror") == 1
    assert after.get("dmg:me:Elk") == 2 and after.get("bf:me:Elk") == 1
    assert not after.get("bf:me:Bear")  # 2 damage on a 2-toughness creature: it dies
    assert after.get("creatures:me") == 1 and after.get("gy:me:Bear", after.get("gy:me")) >= 1
    # the opponent's other creatures are not the copies' targets
    assert not after.get("dmg:opponent:Elk") and after.get("bf:opponent:Bear") == 1
    assert after.get("creatures:opponent") == 3
    assert not any(v for p, v in after.items() if p.startswith("copy:"))  # every copy resolved


def test_the_same_burn_aimed_at_another_creature_makes_no_copies() -> None:
    net, marking = _board()
    after = _cast_at(net, marking, "Elk")
    assert after.get("dmg:opponent:Elk") == 2
    assert not after.get("dmg:opponent:Mirror") and after.get("bf:opponent:Bear") == 1
    assert after.get("creatures:opponent") == 3
    assert not after.get("dmg:me:Elk") and after.get("bf:me:Bear") == 1
