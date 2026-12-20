""""Other creatures you control get +1/+1", read from hand-built Engine IR: the bonus goes away with
its source (CR 611.3a), and its other copies keep only what the copies still there give."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
MARSHAL: dict[str, Any] = {
    "name": "Marshal", "typeLine": "Creature — Human Knight", "manaCost": "{W}{W}{W}", "power": "3", "toughness": "3",
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "modifyPowerToughness",
                              "objects": {"kind": "permanents", "excludeSource": True,
                                          "controller": {"kind": "controllerOf", "object": SELF},
                                          "where": {"kind": "cardTypeContains", "value": "Creature"}},
                              "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]}],
}
KNIGHT: dict[str, Any] = {"name": "Knight", "typeLine": "Creature — Knight", "manaCost": "{1}{W}", "power": "2",
                          "toughness": "2", "rules": []}
TARGET = {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
          "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}
KILL: dict[str, Any] = {"name": "Kill", "typeLine": "Instant", "manaCost": "{B}", "rules": [
    {"kind": "spellAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": [TARGET]},
     "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}]}


def test_an_anthem_goes_away_with_its_source() -> None:
    net = build_petri_net([KILL] * 20, [MARSHAL] * 10 + [KNIGHT] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Kill": 2, "mana:me": 2, "mana:me:B": 2,
                    "bf:opponent:Marshal": 2, "bf:opponent:Knight": 3, "creatures:opponent": 5, "perms:opponent": 5,
                    "boost:opponent:Knight": 2, "tough:opponent:Knight": 2,
                    "boost:opponent:Marshal": 1, "tough:opponent:Marshal": 1})
    once = net.settle(net.fire(marking, "cast:me:Kill@Marshal"))
    assert once["boost:opponent:Knight"] == 1 and not once.get("boost:opponent:Marshal")
    twice = net.settle(net.fire(once, "cast:me:Kill@Marshal"))
    assert not twice.get("boost:opponent:Knight") and not twice.get("tough:opponent:Knight")
