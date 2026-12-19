"""A lord's "+1/+1 to other <type>s you control" counted once on a creature that gained a keyword
(its derived kind reads its parent's lasting bonus); read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, power_of, toughness_of

SELF = {"kind": "self"}
KNIGHTS = {"kind": "subtypeContains", "value": "Knight"}
LORD: dict[str, Any] = {  # other Knights you control get +1/+1; {W}: Knights you control gain double strike
    "name": "Lord", "typeLine": "Creature — Human Knight", "types": ["Creature"], "subtypes": ["Human", "Knight"],
    "manaCost": "{3}{W}", "power": "3", "toughness": "4",
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "modifyPowerToughness", "power": {"kind": "integer", "value": 1},
                              "toughness": {"kind": "integer", "value": 1},
                              "objects": {"kind": "permanents", "excludeSource": True, "where": KNIGHTS,
                                          "controller": {"kind": "controllerOf", "object": SELF}}}]},
              {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{W}"}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "grantKeyword", "keyword": "doubleStrike",
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "object": {"kind": "eachPermanent", "where": KNIGHTS,
                                       "player": {"kind": "controllerOf", "object": SELF}}}]}],
}
SQUIRE: dict[str, Any] = {"name": "Squire", "typeLine": "Creature — Human Knight", "types": ["Creature"],
                          "subtypes": ["Human", "Knight"], "manaCost": "{1}{W}", "power": "2", "toughness": "2",
                          "rules": []}


def test_a_lords_bonus_counts_once_on_a_creature_that_gained_a_keyword() -> None:
    net = build_petri_net([LORD] * 10 + [SQUIRE] * 10, [SQUIRE] * 20)
    marking: dict[str, float] = {}
    for place, weight in net.cards["me:Lord"]["presence"]:
        marking[place] = marking.get(place, 0.0) + weight.value(marking)
    derived = net.kinds[("me", "Squire+doubleStrike")]
    assert power_of("me", "Squire", net.kinds[("me", "Squire")]).value(marking) == 3
    assert power_of("me", "Squire+doubleStrike", derived).value(marking) == 3
    assert toughness_of("me", "Squire+doubleStrike", derived).value(marking) == 3
    assert power_of("me", "Lord+doubleStrike", net.kinds[("me", "Lord+doubleStrike")]).value(marking) == 3
