"""A creature of mine fights a creature of the opponent's, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
BRAWL: dict[str, Any] = {  # target creature you control gets +1/+2 until end of turn; it fights target creature you don't control
    "name": "Brawl", "typeLine": "Sorcery", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "mine", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF},
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}},
                   {"kind": "chooseTargets", "id": "theirs", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": {"kind": "playersExcept", "player": {
                        "kind": "controllerOf", "object": SELF}}, "where": {"kind": "cardTypeContains",
                                                                          "value": "Creature"}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": {"kind": "chosenTarget", "id": "mine"},
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 2}},
                           {"kind": "fightPermanents", "first": {"kind": "chosenTarget", "id": "mine"},
                            "second": {"kind": "chosenTarget", "id": "theirs"}}]}]}


def _ready(net: Any) -> Any:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Brawl": 1,
                    "mana:me": 1, "mana:me:G": 1, "bf:opponent:Wolf": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    return marking


def test_the_pumped_creature_kills_the_other_and_survives_with_its_damage() -> None:
    net = build_petri_net([BRAWL] * 10 + [BEAR] * 10, [WOLF] * 20)
    fights = {t.id for t in net.transitions.values() if t.card == "Brawl" and t.kind == "cast"}
    assert fights and all("@fight:" in f for f in fights)  # no cast without the two creatures
    marking = _ready(net)
    enabled = [f for f in sorted(fights) if net.enabled(marking, net.transitions[f])]
    assert enabled == ["cast:me:Brawl@fight:Bear:Wolf:lives:dies@bf"]  # 3/4 against 3/3
    marking = net.settle(net.fire(marking, enabled[0]))
    assert not marking.get("bf:opponent:Wolf") and marking["gy:opponent:Wolf"] == 1
    assert marking["bf:me:Bear"] == 1 and marking["dmg:me:Bear"] == 3
    assert marking["boostEot:me:Bear"] == 1 and marking["toughEot:me:Bear"] == 2


def test_without_the_pump_both_die() -> None:
    net = build_petri_net([BRAWL] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = _ready(net)
    marking.update({"bf:opponent:Bear": 1, "bf:opponent:Wolf": 0, "dmg:me:Bear": 2})  # already hurt
    enabled = [t.id for t in net.transitions.values() if t.card == "Brawl" and t.kind == "cast" and net.enabled(marking, t)]
    assert enabled == ["cast:me:Brawl@fight:Bear:Bear:dies@bf:dies@bf"]
