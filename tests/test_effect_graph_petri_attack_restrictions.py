"""What keeps a creature from attacking, or makes its attack cost mana; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
BIRD: dict[str, Any] = {"name": "Bird", "typeLine": "Creature — Bird", "manaCost": "{1}{U}", "power": "1",
                        "toughness": "1", "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flying"}}]}
SKY_WALL: dict[str, Any] = {  # creatures with flying can't attack you
    "name": "Sky Wall", "typeLine": "Enchantment", "manaCost": "{G}",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [{
        "kind": "cantAttackSourceController", "defenders": "playerAndPlaneswalkers",
        "objects": {"kind": "permanents", "where": {"kind": "and", "operands": [
            {"kind": "cardTypeContains", "value": "Creature"}, {"kind": "hasKeyword", "value": "flying"}]}}}]}],
}
TOLL: dict[str, Any] = {  # creatures can't attack you unless their controller pays {1} for each of them
    "name": "Toll", "typeLine": "Enchantment", "manaCost": "{W}",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [{
        "kind": "attackTax", "amount": {"kind": "integer", "value": 1}, "protectPlaneswalkers": True,
        "protectedPlayer": {"kind": "controllerOf", "object": SELF}}]}],
}


def _attacking(net: Any, extra: dict[str, float]) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"bf:me:Bear": 1, "bf:me:Bird": 1, "creatures:me": 2, "perms:me": 2, "attacks:me": 2, **extra})
    return marking


def test_a_flyer_cant_attack_while_the_restriction_stays_a_ground_creature_can() -> None:
    net = build_petri_net([BEAR] * 10 + [BIRD] * 10, [SKY_WALL] * 20)
    marking = _attacking(net, {"bf:opponent:Sky Wall": 1, "perms:opponent": 1, "prohibit:attack:me:Sky Wall": 1})
    ready = {t.id for t in net.enabled_transitions(marking)}
    assert "attack:me:Bear" in ready and "attack:me:Bird" not in ready
    marking["prohibit:attack:me:Sky Wall"] = 0
    assert "attack:me:Bird" in {t.id for t in net.enabled_transitions(marking)}


def test_an_attack_tax_is_paid_per_attacker_and_never_on_a_spell() -> None:
    net = build_petri_net([BEAR] * 10 + [BIRD] * 10, [TOLL] * 20)
    assert net.transitions["cast:me:Bear"].generic[1].value({"bf:opponent:Toll": 1}) == 1  # its own {1} only
    marking = _attacking(net, {"bf:opponent:Toll": 1, "perms:opponent": 1})
    assert "attack:me:Bear" not in {t.id for t in net.enabled_transitions(marking)}  # no mana: no attack
    marking.update({"mana:me": 1, "mana:me:G": 1})
    after = net.fire(marking, "attack:me:Bear")
    assert after["atk:me:Bear"] == 1 and after.get("mana:me", 0) == 0 and after.get("mana:me:G", 0) == 0
    assert "attack:me:Bird" not in {t.id for t in net.enabled_transitions(after)}
