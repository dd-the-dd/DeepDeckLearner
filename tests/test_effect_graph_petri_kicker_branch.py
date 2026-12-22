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
    after = net.fire(marking, "cast:me:Offering@Ogre:marked")
    assert after["bf:opponent:Ogre"] == 1 and not after.get("gy:opponent:Ogre")  # a 4/4 survives -2/-2
    # on that creature, not on its kind (the opponent has several): read as damage marked on it
    assert after["dmg:opponent:Ogre"] == 2 and not after.get("toughEot:opponent:Ogre")


CONTROLLER = {"kind": "controllerOf", "object": SELF}
MARTYR: dict[str, Any] = {  # when it dies, you gain 2 life
    "name": "Martyr", "typeLine": "Creature — Cleric", "manaCost": "{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
               "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": {"kind": "integer", "value": 2}}]}]}


def test_a_kicker_that_sacrifices_a_creature_has_a_kicked_cast_per_creature() -> None:
    net = build_petri_net([OFFERING] * 10 + [MARTYR] * 10, [OGRE] * 20)
    kicked = [t for t in net.transitions.values() if t.kind == "cast" and t.id.startswith("cast:me:Offering@kicked")]
    assert kicked and all(t.provenance.get("kicked") for t in kicked)
    assert not net.unclassified.get("kicked:modifyPowerToughness")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Offering": 1, "mana:me": 2, "mana:me:B": 2,
                    "bf:me:Martyr": 1, "creatures:me": 1, "perms:me": 1,
                    "bf:opponent:Ogre": 1, "creatures:opponent": 1, "perms:opponent": 1})
    # it waits on the stack: the Martyr's death trigger resolves before it (CR 603.3b)
    move = next(t for t in kicked if t.provenance.get("sacrifices") == "Martyr" and t.provenance.get("target") == "Ogre"
                and any(p == "bf:opponent:Ogre" for p, _ in t.reads))
    waiting = net.settle(net.fire(marking, move))
    assert waiting.get("lifeGained:me") == 2 and waiting.get("bf:opponent:Ogre") == 1
    after = net.resolve_held(waiting)
    assert not after.get("bf:me:Martyr") and after.get("gy:me:Martyr") == 1  # sacrificed, it died
    assert after.get("lifeGained:me") == 2  # its death trigger
    assert not after.get("bf:opponent:Ogre") and after.get("gy:opponent") == 1  # -5/-5 kills a 4/4
    # no creature to sacrifice: no kicked cast
    bare = {**marking, "bf:me:Martyr": 0, "creatures:me": 0, "perms:me": 0}
    assert not any(net.enabled(bare, t) for t in kicked)
