""""Target creature gets -2/-2; if this spell was kicked, -5/-5 instead", read from hand-built Engine
IR: the net casts it without its kicker, so the target gets -2/-2."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
TARGET = {"id": "targetPermanent", "kind": "chosenTarget"}


def shrink(x: int) -> dict[str, Any]:
    return {"kind": "modifyPowerToughness", "object": TARGET, "duration": {"kind": "untilEndOfCurrentTurn"},
            "power": {"kind": "integer", "value": -x}, "toughness": {"kind": "integer", "value": -x}}


OFFERING: dict[str, Any] = {
    "name": "Offering", "typeLine": "Instant", "manaCost": "{1}{B}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {
                  "kind": "kicker", "repeatable": False,
                  "cost": {"kind": "sacrificePermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}}},
              {"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "conditional", "condition": {"kind": "wasKicked", "spell": SELF},
                            "then": [shrink(5)], "else": [shrink(2)]}]}],
}
OGRE: dict[str, Any] = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{3}{R}", "power": "4",
                        "toughness": "4", "rules": []}


def test_an_unkicked_spell_does_its_else_branch() -> None:
    net = build_petri_net([OFFERING] * 20, [OGRE] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Offering": 1, "mana:me": 2, "mana:me:B": 2,
                    "bf:opponent:Ogre": 1, "creatures:opponent": 1, "perms:opponent": 1})
    after = net.fire(marking, "cast:me:Offering@Ogre")
    assert after["bf:opponent:Ogre"] == 1 and not after.get("gy:opponent:Ogre")  # a 4/4 survives -2/-2
    assert after["boostEot:opponent:Ogre"] == -2 and after["toughEot:opponent:Ogre"] == -2
