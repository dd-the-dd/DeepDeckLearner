"""A player who lost has left the game (CR 800.4a): a trigger of theirs no longer resolves. The
creature that dies in the combat damage that kills its controller's opponent does not drain its
own controller through the loser's "whenever a creature an opponent controls dies" trigger."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
DRAINER: dict[str, Any] = {
    "name": "Drainer", "typeLine": "Creature — Horror", "manaCost": "{5}", "power": "5", "toughness": "5",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentDied", "where": {"kind": "cardTypeContains", "value": "Creature"},
                         "player": {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": SELF}}},
               "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2},
                            "player": {"kind": "controllerOf", "object": {"kind": "triggeringPermanent"}}}]}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_the_losers_trigger_does_not_drain_the_winner() -> None:
    net = build_petri_net([BEAR] * 20, [DRAINER] * 20)
    marking = initial_marking(net, active="me", step="declareBlockers")
    # I am at 1, the opponent at 2: of my two attacking bears, the blocked one dies as the other's
    # damage kills the opponent
    marking.update({"atk:me:Bear": 2, "creatures:me": 2, "perms:me": 2, "bf:opponent:Drainer": 1,
                    "creatures:opponent": 1, "perms:opponent": 1, "lifeLost:me": 19, "lifeLost:opponent": 18})
    for move in ("block:me:Bear:opponent:Drainer", "pass:me:declareBlockers", "pass:me:firstStrikeDamage"):
        marking = net.settle(net.fire(marking, move))
    assert marking.get("gy:me:Bear") == 1 and marking.get("Lost:opponent") == 1
    assert not marking.get("Lost:me") and marking.get("lifeLost:me") == 19
