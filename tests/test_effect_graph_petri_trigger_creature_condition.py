"""A trigger with an intervening "if your opponents control no creatures" (CR 603.4): it
resolves only while the condition holds, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
LONER: dict[str, Any] = {"name": "Loner", "typeLine": "Creature — Beast", "manaCost": "{3}", "power": "4",
                         "toughness": "4", "rules": [{
                             "kind": "triggeredAbility", "source": SELF,
                             "event": {"kind": "stepBegan", "step": "upkeep",
                                       "player": {"kind": "controllerOf", "object": SELF}},
                             "condition": {"kind": "compare", "operator": "<=", "right": {"kind": "integer", "value": 0},
                                           "left": {"kind": "countPermanentsControlledByOpponents",
                                                    "player": {"kind": "controllerOf", "object": SELF},
                                                    "where": {"kind": "cardTypeContains", "value": "Creature"}}},
                             "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 4}, "source": SELF,
                                          "recipient": {"kind": "controllerOf", "object": SELF}}]}]}
WOLF = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}


def test_the_trigger_resolves_only_while_its_condition_holds() -> None:
    net = build_petri_net([WOLF] * 10, [LONER] * 10)
    fires, unmet = net.transitions["trigger:opponent:Loner:0"], net.transitions["trigger:opponent:Loner:0:unmet"]
    place = unmet.inputs[0][0]
    pending = {place: 1.0, "creatures:me": 1.0}
    assert net.enabled(pending, unmet) and not net.enabled(pending, fires)
    alone = {place: 1.0}
    assert net.enabled(alone, fires) and not net.enabled(alone, unmet)
    assert net.fire(alone, fires.id).get("lifeLost:opponent") == 4
