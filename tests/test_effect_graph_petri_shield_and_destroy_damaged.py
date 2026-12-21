"""A regeneration shield against lethal combat damage (CR 701.15b, 704.5g), and "whenever this
creature deals combat damage to a creature, destroy that creature" after it: one shield, two
destructions, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
WURM: dict[str, Any] = {"name": "Wurm", "typeLine": "Creature — Wurm", "manaCost": "{3}{B}{B}", "power": "4",
                        "toughness": "4", "rules": []}
OGRE: dict[str, Any] = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{4}{R}", "power": "5",
                        "toughness": "5", "rules": []}
IMP: dict[str, Any] = {
    "name": "Imp", "typeLine": "Creature — Imp", "manaCost": "{2}{B}", "power": "5", "toughness": "5", "rules": [
        {"kind": "triggeredAbility", "source": SELF,
         "event": {"kind": "damageDealtBySource", "source": SELF, "combatOnly": True,
                   "recipient": {"kind": "permanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
         "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "triggeringPermanent"}}]}]}


MEND: dict[str, Any] = {  # regenerate target creature
    "name": "Mend", "typeLine": "Instant", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [{"kind": "installRegenerationShield", "object": {"kind": "chosenTarget", "id": "target"},
                     "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}


def _combat(blocker: str) -> dict[str, float]:
    net = build_petri_net([WURM] * 10 + [MEND] * 10, [IMP] * 10 + [OGRE] * 10)
    assert "shield:me:Wurm" in net.places
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({"atk:me:Wurm": 1, "creatures:me": 1, "perms:me": 1, f"bf:opponent:{blocker}": 1,
                    "creatures:opponent": 1, "perms:opponent": 1, "shield:me:Wurm": 1})
    marking = net.settle(net.fire(marking, f"block:me:Wurm:opponent:{blocker}"))
    for step in ("declareBlockers", "combatDamage", "endCombat"):  # no first strike: no first-strike step
        marking = net.settle(net.fire(marking, f"pass:me:{step}"))
    return marking


def test_the_shield_saves_the_creature_from_lethal_damage() -> None:
    after = _combat("Ogre")
    assert after["tapped:me:Wurm"] == 1 and not after.get("gy:me") and not after.get("shield:me:Wurm")
    assert after["creatures:me"] == 1 and not after.get("dmg:me:Wurm")


def test_the_destroy_trigger_after_the_shield_was_used_kills_it() -> None:
    after = _combat("Imp")
    assert not after.get("tapped:me:Wurm") and after["gy:me"] == 1 and not after.get("creatures:me")
    assert not after.get("doom:me:Wurm")
