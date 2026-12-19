"""A trigger on life gained that reads how much was gained, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


LEECHER: dict[str, Any] = {  # whenever you gain life, target opponent loses that much life
    "name": "Leecher", "typeLine": "Enchantment", "manaCost": "{B}",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "lifeGained", "player": CONTROLLER},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players", "where": {"kind": "isOpponentOf", "player": CONTROLLER}}}]},
               "effects": [{"kind": "loseLife", "amount": {"kind": "decisionResult", "decisionId": "lifeGainedAmount"},
                            "player": {"kind": "chosenTarget", "id": "targetPlayer"}}]}],
}
SALVE: dict[str, Any] = {  # you gain 3 life
    "name": "Salve", "typeLine": "Sorcery", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 3}, "player": CONTROLLER}]}],
}


def test_a_life_gain_trigger_makes_the_opponent_lose_that_much() -> None:
    net = build_petri_net([LEECHER] * 5 + [SALVE] * 5, [BEAR] * 20)
    assert "trigger:me:Leecher:0^self" not in net.transitions  # target opponent: never its controller
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Salve": 1, "mana:me": 1, "mana:me:W": 1})
    alone = net.fire(dict(marking), "cast:me:Salve")
    assert alone.get("trig:me:Leecher:0:amount", 0) == 0  # no listener there: nothing waits
    marking = net.fire({**marking, "bf:me:Leecher": 1}, "cast:me:Salve")
    marking = net.fire(marking, "trigger:me:Leecher:0")
    assert marking["lifeGained:me"] == 3 and marking["lifeLost:opponent"] == 3
    marking = net.fire({**marking, "bf:me:Leecher": 0, "tapped:me:Leecher": 1, "hand:me:Salve": 1, "hand:me": 1,
                        "mana:me": 1, "mana:me:W": 1}, "cast:me:Salve")  # a tapped listener triggers too
    marking = net.fire(marking, "trigger:me:Leecher:0")
    assert marking["lifeLost:opponent"] == 6
