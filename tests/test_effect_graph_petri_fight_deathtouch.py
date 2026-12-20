"""A fight with a deathtouch creature: any damage it deals kills (CR 702.2b); read from hand-built
Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
FIGHT: dict[str, Any] = {  # target creature you control fights target creature you don't control
    "name": "Fight", "typeLine": "Sorcery", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "a", "kind": "chooseTargets", "minimum": 1, "maximum": 1, "candidates": {
                       "kind": "permanents", "where": CREATURE, "controller": {"kind": "controllerOf", "object": SELF}}},
                   {"id": "b", "kind": "chooseTargets", "minimum": 1, "maximum": 1, "candidates": {
                       "kind": "permanents", "where": CREATURE,
                       "controller": {"kind": "playersExcept", "player": {"kind": "controllerOf", "object": SELF}}}}]},
               "effects": [{"kind": "fightPermanents", "first": {"kind": "chosenTarget", "id": "a"},
                            "second": {"kind": "chosenTarget", "id": "b"}}]}],
}
SNAKE: dict[str, Any] = {"name": "Snake", "typeLine": "Creature — Snake", "manaCost": "{G}", "power": "1",
                         "toughness": "1", "rules": [{"kind": "keywordAbility", "source": SELF,
                                                      "ability": {"kind": "deathtouch"}}]}
BIG: dict[str, Any] = {"name": "Big", "typeLine": "Creature — Giant", "manaCost": "{6}", "power": "8",
                       "toughness": "8", "rules": []}


def test_a_deathtouch_creature_kills_what_it_fights() -> None:
    net = build_petri_net([FIGHT] * 10 + [SNAKE] * 10, [BIG] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Fight": 1, "mana:me": 1, "mana:me:G": 1,
                    "bf:me:Snake": 1, "creatures:me": 1, "perms:me": 1,
                    "bf:opponent:Big": 1, "creatures:opponent": 1, "perms:opponent": 1})
    marking = net.settle(net.fire(marking, "cast:me:Fight@fight:Snake:Big"))
    assert marking.get("bf:opponent:Big", 0) == 0 and marking["gy:opponent:Big"] == 1
    assert marking.get("bf:me:Snake", 0) == 0  # 8 damage on a 1/1
