"""Targets a filter reads in combat and an effect on what the target was, read from hand-built
Engine IR: "exile target attacking or blocking creature" has a variant per creature in combat
only (none in the main phase, where the Engine offers no target), and "if it was a <subtype>,
you gain 5 life" happens on the variants whose target has that subtype only. Damage to "any
target" may also be aimed at a creature of the caster's own."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
IN_COMBAT = {"kind": "and", "operands": [{"kind": "or", "operands": [{"kind": "isAttacking"}, {"kind": "isBlocking"}]},
                                         {"kind": "cardTypeContains", "value": "Creature"}]}
BANISH: dict[str, Any] = {
    "name": "Banish", "typeLine": "Instant", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": IN_COMBAT}}]},
               "effects": [{"kind": "exilePermanent", "permanent": TARGET},
                           {"kind": "conditional",
                            "condition": {"kind": "departedObjectMatches", "object": TARGET,
                                          "where": {"kind": "subtypeContains", "value": "Dragon"}},
                            "then": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 5},
                                      "player": {"kind": "controllerOf", "object": SELF}}]}]}],
}
ZAP: dict[str, Any] = {  # {T}: 1 damage to any target
    "name": "Zapper", "typeLine": "Creature — Wizard", "manaCost": "{1}{R}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "anyTarget"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                            "recipient": {"kind": "chosenTarget", "id": "target"}}]}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
DRAKE: dict[str, Any] = {"name": "Drake", "typeLine": "Creature — Dragon", "manaCost": "{1}{R}",
                         "power": "2", "toughness": "2", "rules": []}


def test_an_attacking_or_blocking_target_exists_only_in_combat() -> None:
    net = build_petri_net([BANISH] * 10 + [BEAR] * 10, [BEAR] * 10 + [DRAKE] * 10)
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Banish"]
    assert casts and all(t.provenance.get("target") for t in casts)  # no untargeted move
    places = {p.split(":", 1)[0] for t in casts for p, _ in t.inputs if p.split(":", 2)[2:] == [t.provenance["target"]]}
    # an attacker stays one until combat ends: between its strikes, once it struck, or blocked
    assert places - {"blockedKind"} == {"atk", "struck", "done", "blocking"}
    assert any(p.startswith("pair:") for t in casts for p, _ in t.inputs)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"hand:me": 1, "hand:me:Banish": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:opponent:Drake": 1, "creatures:opponent": 1, "perms:opponent": 1})
    assert not any(net.enabled(marking, t) for t in casts)  # in the main phase: no target
    marking.update({"bf:opponent:Drake": 0, "atk:opponent:Drake": 1})
    assert any(net.enabled(marking, t) for t in casts)


def test_the_life_gain_needs_the_target_to_have_been_of_the_subtype() -> None:
    net = build_petri_net([BANISH] * 10 + [BEAR] * 10, [BEAR] * 10 + [DRAKE] * 10)
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Banish"]
    gains = {t.provenance["target"]: any(p == "lifeGained:me" for p, _ in t.outputs) for t in casts}
    assert gains == {"Drake": True, "Bear": False}
    marking = initial_marking(net, active="opponent", step="declareAttackers")
    marking.update({"hand:me": 1, "hand:me:Banish": 1, "mana:me": 1, "mana:me:W": 1,
                    "atk:opponent:Drake": 1, "creatures:opponent": 1, "perms:opponent": 1})
    cast = next(t for t in casts if t.provenance["target"] == "Drake" and net.enabled(marking, t))
    after = net.resolve_held(net.fire(marking, cast))
    assert after["lifeGained:me"] == 5 and not after.get("atk:opponent:Drake")


def test_any_target_damage_lists_my_own_creatures() -> None:
    net = build_petri_net([ZAP] * 10 + [BEAR] * 10, [BEAR] * 20)
    pings = [t for t in net.transitions.values() if t.kind == "activate" and t.card == "Zapper"]
    mine = {t.provenance["target"] for t in pings if t.id.split("@source")[0].endswith(":mine")}
    assert {"Bear", "Zapper"} <= mine
    theirs = {t.provenance.get("target") for t in pings if not t.id.split("@source")[0].endswith(":mine")}
    assert "Bear" in theirs and None in theirs  # the opponent's creatures and a player stay
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Zapper": 1, "tapped:me:Bear": 1, "creatures:me": 2, "perms:me": 2})
    own = next(t for t in pings if t.id == "act:me:Zapper:0@Bear:marked:mine")
    assert net.enabled(marking, own)  # any one of the kind, ready or tapped
    after = net.settle(net.fire(marking, own))
    assert after["dmg:me:Bear"] == 1 and after["tapped:me:Zapper"] == 1
