"""A replacement that puts more counters on its controller's permanents, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
SNAKE: dict[str, Any] = {  # counters put on your creatures: that many plus one instead
    "name": "Snake", "typeLine": "Creature — Snake", "manaCost": "{B}{G}", "power": "2", "toughness": "3",
    "rules": [{"kind": "staticAbility", "source": {"kind": "self"},
               "activeWhile": {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "replaceEventQuantity",
                              "quantity": {"kind": "add", "left": {"kind": "eventQuantity"},
                                           "right": {"kind": "integer", "value": 1}},
                              "event": {"kind": "counterPlacement", "minimum": 1, "origin": "any", "player": CONTROLLER,
                                        "recipientKind": "permanent",
                                        "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}],
}
WITHER: dict[str, Any] = {  # put a -1/-1 counter on each creature your opponents control
    "name": "Wither", "typeLine": "Sorcery", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "effects": [{"kind": "putCounters", "counter": "-1/-1", "count": {"kind": "integer", "value": 1},
                            "permanent": {"kind": "eachPermanent", "player": {"kind": "opponentsOf", "player": CONTROLLER},
                                          "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}],
}


def test_a_counter_replacement_adds_its_bonus_while_its_source_is_there() -> None:
    net = build_petri_net([WITHER] * 20, [SNAKE] * 5 + [BEAR] * 15)
    assert "modifier:replaceEventQuantity" not in net.unclassified
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Wither": 1, "mana:me": 1, "mana:me:B": 1,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1})
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Wither"]
    plain = [t for t in casts if net.enabled(marking, t)]
    assert len(plain) == 1 and net.fire(marking, plain[0])["boost:opponent:Bear"] == -1  # no replacement
    snaked = {**marking, "ctrPlus:opponent": 1}
    plus = [t for t in casts if net.enabled(snaked, t)]
    assert len(plus) == 1 and net.fire(snaked, plus[0])["boost:opponent:Bear"] == -2  # that many plus one
