"""An X sorcery whose "if X is 5 or more, destroy each other creature" is read from hand-built
Engine IR: one cast per X, paying X more mana, gaining X life; only the casts with X of 5 or more
destroy the creatures."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
X = {"kind": "decisionResult", "decisionId": "xValue"}
DUSK: dict[str, Any] = {
    "name": "Dusk", "typeLine": "Sorcery", "manaCost": "{X}{W}{W}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "gainLife", "amount": X, "player": {"kind": "controllerOf", "object": SELF}},
        {"kind": "conditional", "else": [],
         "condition": {"kind": "compare", "left": X, "operator": ">=", "right": {"kind": "integer", "value": 5}},
         "then": [{"kind": "destroyPermanent", "permanent": {
             "kind": "eachPermanent", "excludeSource": True,
             "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}]}],
}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def _marking(net: Any, mana: int) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Dusk": 1, "mana:me": mana, "mana:me:W": mana,
                    "bf:opponent:Wolf": 2, "creatures:opponent": 2, "perms:opponent": 2})
    return marking


def test_below_the_threshold_the_creatures_stay() -> None:
    net = build_petri_net([DUSK] * 10 + [WOLF] * 10, [WOLF] * 20)
    marking = _marking(net, 3)
    assert not net.enabled(marking, net.transitions["cast:me:Dusk:n2"])  # X = 2 costs 4
    after = net.settle(net.fire(marking, "cast:me:Dusk:n1"))
    assert after["lifeGained:me"] == 1 and not after.get("mana:me")
    assert after["bf:opponent:Wolf"] == 2 and not after.get("gy:opponent")


def test_at_the_threshold_each_creature_is_destroyed() -> None:
    net = build_petri_net([DUSK] * 10 + [WOLF] * 10, [WOLF] * 20)
    after = net.settle(net.fire(_marking(net, 7), "cast:me:Dusk:n5"))
    assert after["lifeGained:me"] == 5 and not after.get("mana:me")
    assert not after.get("bf:opponent:Wolf") and after["gy:opponent"] == 2


def test_the_opponents_x_has_no_largest_number() -> None:
    net = build_petri_net([WOLF] * 20, [DUSK] * 10 + [WOLF] * 10)
    assert not any(p == "approxXCap" for t in net.transitions.values() for p, _ in t.outputs)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"hand:opponent": 1, "hand:opponent:Dusk": 1, "mana:opponent": 25, "mana:opponent:W": 25,
                    "bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1})
    after = net.settle(net.fire(marking, "cast:opponent:Dusk:n23"))
    assert after["lifeGained:opponent"] == 23 and not after.get("bf:me:Wolf")
