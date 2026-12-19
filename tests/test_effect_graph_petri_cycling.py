"""Cycling, an ability activated from the hand, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


CYCLER: dict[str, Any] = {  # cycling {2}: discard it from your hand, draw a card
    "name": "Cycler", "typeLine": "Sorcery", "manaCost": "{4}{U}",
    "rules": [{"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {
        "kind": "cycling", "activationZone": "hand", "cost": {"kind": "payMana", "manaCost": "{2}"},
        "costs": [{"kind": "discardCard", "card": {"kind": "self"}}],
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": CONTROLLER}]}}],
}


def test_cycling_discards_the_card_from_hand_to_draw() -> None:
    net = build_petri_net([CYCLER] * 20, [BEAR] * 20)
    cycle = net.transitions["act:me:Cycler:0"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Cycler": 1, "mana:me": 2, "mana:me:U": 2})
    assert net.enabled(marking, cycle) and not net.enabled({**marking, "mana:me": 1, "mana:me:U": 1}, cycle)
    marking = net.fire(marking, cycle)
    assert marking.get("hand:me:Cycler", 0) == 0 and marking["gy:me:Cycler"] == 1
    assert marking["discarded:me"] == 1 and marking["drawReq:me"] == 1  # discarded once, then a draw
