"""A discard that is a cost (an ability's cost, an optional payment's) needs the card: it cannot be
paid from an empty hand; a discard that is an effect takes what the hand holds; read from
hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
RAGER: dict[str, Any] = {  # at the beginning of combat on your turn, you may discard a card; if you do, +3/+0
    "name": "Rager", "typeLine": "Creature — Vampire", "manaCost": "{R}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "stepBegan", "player": YOU, "step": "beginCombat"},
               "effects": [{"kind": "optionalPayCostPerformEffects", "player": YOU, "declineEffects": [],
                            "cost": {"kind": "discardCard", "where": None},
                            "effects": [{"kind": "modifyPowerToughness", "object": SELF,
                                         "duration": {"kind": "untilEndOfCurrentTurn"},
                                         "power": {"kind": "integer", "value": 3},
                                         "toughness": {"kind": "integer", "value": 0}}]}]}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_an_optional_discard_cost_cannot_be_paid_from_an_empty_hand() -> None:
    net = build_petri_net([RAGER] * 10 + [BEAR] * 10, [BEAR] * 20)
    paid, declined = net.transitions["trigger:me:Rager:0"], net.transitions["trigger:me:Rager:0:declined"]
    marking = initial_marking(net, active="me", step="beginCombat")
    marking.update({"trig:me:Rager:0": 1, "bf:me:Rager": 1, "hand:me": 0})
    assert not net.enabled(marking, paid) and net.enabled(marking, declined)
    marking["hand:me"] = 1
    assert net.enabled(marking, paid)
