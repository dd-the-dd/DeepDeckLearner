"""An Aura stays on its creature when a spell grants a keyword to each creature its controller
controls, read from hand-built Engine IR: the creature moves to the kind with the keyword, its Aura
along, and does not fall (CR 704.5m only for an Aura attached to nothing legal)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
EACH_MINE = {"kind": "eachPermanent", "player": {"kind": "controllerOf", "object": SELF}, "where": CREATURE}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
WINGS: dict[str, Any] = {  # enchant creature; enchanted creature gets +1/+1 and has flying
    "name": "Wings", "typeLine": "Enchantment — Aura", "manaCost": "{1}{U}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}},
            {"kind": "grantKeyword", "keyword": "flying", "objects": {"kind": "attachedPermanent", "attachment": SELF}}]}]}
STAMPEDE: dict[str, Any] = {  # creatures you control get +2/+2 and gain trample until end of turn
    "name": "Stampede", "typeLine": "Sorcery", "manaCost": "{2}{G}{G}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "modifyPowerToughness", "object": EACH_MINE, "duration": {"kind": "untilEndOfCurrentTurn"},
             "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}},
            {"kind": "grantKeyword", "keyword": "trample", "object": EACH_MINE,
             "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}


def test_the_aura_follows_its_creature_into_the_granted_kind() -> None:
    net = build_petri_net([WOLF] * 8 + [WINGS] * 6 + [STAMPEDE] * 6)
    winged = "Wolf+flying"
    assert f"enchants:me:Wings:me:{winged}" in net.places
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Stampede": 1, "mana:me": 4, "mana:me:G": 4, f"bf:me:{winged}": 1,
                    "creatures:me": 1, "bf:me:Wings": 1, "perms:me": 2, f"enchants:me:Wings:me:{winged}": 1})
    granted = dict(net.transitions["cast:me:Stampede"].transfers)[f"bf:me:{winged}"].split(":", 2)[2]
    assert "trample" in granted and "flying" in granted
    after = net.settle(net.fire(marking, "cast:me:Stampede"))
    assert after[f"bf:me:{granted}"] == 1
    assert after["bf:me:Wings"] == 1 and not after.get("gy:me:Wings")
    assert after[f"enchants:me:Wings:me:{granted}"] == 1 and not after.get(f"enchants:me:Wings:me:{winged}")
