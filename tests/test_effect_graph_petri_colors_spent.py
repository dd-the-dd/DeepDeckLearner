""""This creature enters with a +1/+1 counter for each colour of mana spent to cast it", read from
hand-built Engine IR: on the card itself and on a clone that copies it, one cast per set of colours
paid, each entering as a kind of its own with that many counters in its body."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ENTERS = {"kind": "wouldEnterBattlefield", "object": SELF}
CLERIC: dict[str, Any] = {
    "name": "Cleric", "typeLine": "Creature — Human Cleric", "manaCost": "{3}{G}", "power": "2", "toughness": "3",
    "rules": [{"kind": "replacementEffect", "source": SELF, "event": ENTERS, "replacement": [
        {"kind": "putEnteringCounters", "counter": "+1/+1", "count": {"kind": "colorsOfManaSpentToCastSource"}}]}],
}
MIMIC: dict[str, Any] = {
    "name": "Mimic", "typeLine": "Creature — Shapeshifter", "manaCost": "{2}{U}", "power": "0", "toughness": "0",
    "rules": [{"kind": "replacementEffect", "source": SELF, "event": ENTERS,
               "decisions": [{"id": "entryCopy", "kind": "chooseBattlefieldPermanent", "optional": True,
                              "controlledByEnteringController": True,
                              "where": {"kind": "cardTypeContains", "value": "Creature"}}],
               "replacement": [{"kind": "copyEnteringPermanent", "decisionId": "entryCopy", "tapped": False}]}],
}
LANDS = [{"name": name, "typeLine": f"Basic Land — {name}", "rules": []} for name in ("Forest", "Island", "Plains")]


def test_a_creature_enters_with_a_counter_per_colour_spent() -> None:
    net = build_petri_net([CLERIC] * 6 + [MIMIC] * 6 + [land for land in LANDS for _ in range(4)])
    assert (net.kinds[("me", "Cleric [3]")]["power"], net.kinds[("me", "Cleric [3]")]["toughness"]) == (5, 6)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Cleric": 1, "mana:me": 4, "mana:me:G": 2, "mana:me:U": 1, "mana:me:W": 1})
    assert net.fire(marking, "cast:me:Cleric@colors:UW")["new:me:Cleric [3]"] == 1
    assert net.fire(marking, "cast:me:Cleric")["new:me:Cleric [1]"] == 1  # green alone: one counter
    # a clone of one that entered with 2 counters, cast with blue, green and white: the card's 3
    # counters, not the copied creature's 2, and the creature already there keeps its own
    marking.update({"hand:me": 1, "hand:me:Mimic": 1, "hand:me:Cleric": 0, "bf:me:Cleric [2]": 1})
    clone = net.fire(marking, "cast:me:Mimic~copy:Cleric [2]@colors:GW")
    assert clone["new:me:Cleric [3]"] == 1 and clone["bf:me:Cleric [2]"] == 1
