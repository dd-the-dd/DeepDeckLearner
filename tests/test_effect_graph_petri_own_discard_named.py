""""When this creature enters, discard a card", read from hand-built Engine IR: its controller
chooses the card, so one move per card of theirs takes that card from their hand to their
graveyard by name."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BRUTE: dict[str, Any] = {
    "name": "Brute", "typeLine": "Creature — Berserker", "manaCost": "{1}{R}", "power": "4", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "discardCards", "count": {"kind": "integer", "value": 1},
                            "player": {"kind": "controllerOf", "object": SELF}}]}],
}
SPARK: dict[str, Any] = {"name": "Spark", "typeLine": "Instant", "manaCost": "{R}", "rules": []}
ROCK: dict[str, Any] = {"name": "Rock", "typeLine": "Instant", "manaCost": "{1}", "rules": []}


def test_the_controller_discards_the_card_they_choose() -> None:
    net = build_petri_net([BRUTE] * 8 + [SPARK] * 6 + [ROCK] * 6)
    # one cast per card discarded (`discards`), named once (not by two expansions)
    named = {card: [t for t, m in net.transitions.items() if t.startswith("cast:me:Brute") and "@" not in t
                    and m.provenance.get("discards") == card] for card in ("Spark", "Rock")}
    assert all(len(ids) == 1 for ids in named.values()), named
    spark = named["Spark"][0]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Brute": 1, "hand:me:Spark": 1, "hand:me:Rock": 1,
                    "mana:me": 2, "mana:me:R": 2})
    after = net.settle(net.fire(marking, spark))
    assert after["gy:me:Spark"] == 1 and not after.get("hand:me:Spark") and after["hand:me:Rock"] == 1
    assert after["hand:me"] == 1 and after["gy:me"] == 1
