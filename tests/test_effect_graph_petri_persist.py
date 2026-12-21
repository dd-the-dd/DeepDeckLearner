"""Persist, read from hand-built Engine IR (CR 702.79a): a creature that dies without -1/-1 counters
returns with one, as a kind of its own; dying again with it, it stays in the graveyard. A +1/+1
counter put on it cancels its -1/-1 counter (CR 704.5q): it is of its card's kind again, and
persists again."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "castingDeclaration", "decisions": [
    {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
     "candidates": {"kind": "permanents", "where": CREATURE}}]}
GHOST: dict[str, Any] = {
    "name": "Ghost", "typeLine": "Creature — Spirit", "manaCost": "{1}{B}", "power": "2", "toughness": "2",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "persist"}, "source": SELF}],
}
WITHER: dict[str, Any] = {  # target creature gets -2/-2 until end of turn
    "name": "Wither", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF, "declaration": TARGET,
               "effects": [{"kind": "modifyPowerToughness", "object": {"kind": "chosenTarget", "id": "target"},
                            "power": {"kind": "integer", "value": -2}, "toughness": {"kind": "integer", "value": -2},
                            "duration": {"kind": "untilEndOfTurn"}}]}],
}
GROW: dict[str, Any] = {  # put a +1/+1 counter on target creature
    "name": "Grow", "typeLine": "Instant", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF, "declaration": TARGET,
               "effects": [{"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1},
                            "permanent": {"kind": "chosenTarget", "id": "target"}}]}],
}


def _net() -> Any:
    return build_petri_net([WITHER] * 10 + [GROW] * 10, [GHOST] * 20)


def _marking(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"creatures:opponent": 1, "perms:opponent": 1, "hand:me": 2, "hand:me:Wither": 1,
                    "hand:me:Grow": 1, "mana:me": 2, "mana:me:B": 1, "mana:me:G": 1, **tokens})
    return marking


def _cast(net: Any, marking: dict[str, float], card: str, kind: str) -> dict[str, float]:
    move = net.transitions[f"cast:me:{card}#opponent:{kind}" if card == "Grow" else f"cast:me:{card}@{kind}"]
    return net.settle(net.fire(marking, move))


def test_a_persist_creature_returns_with_a_minus_counter_then_dies_for_good() -> None:
    net = _net()
    back = net.kinds[("opponent", "Ghost [-1]")]
    assert (back["power"], back["toughness"], back["counted"]) == (1, 1, -1)
    marking = _marking(net, **{"bf:opponent:Ghost": 1})
    died = net.fire(marking, "cast:me:Wither@Ghost")
    assert died.get("trig:opponent:Ghost:persist") == 1 and net.transitions["trigger:opponent:Ghost:persist"].urgent
    returned = net.settle(died)  # nothing to choose: it returns at once
    assert returned["new:opponent:Ghost [-1]"] == 1 and not returned.get("gy:opponent:Ghost")
    # with its -1/-1 counter it dies for good
    marking = _marking(net, **{"bf:opponent:Ghost [-1]": 1, "mana:me": 1, "mana:me:G": 0})
    again = _cast(net, marking, "Wither", "Ghost [-1]")
    assert again.get("gy:opponent:Ghost") == 1 and not again.get("trig:opponent:Ghost:persist")


def test_a_plus_counter_cancels_the_minus_counter_and_it_persists_again() -> None:
    net = _net()
    marking = _marking(net, **{"bf:opponent:Ghost [-1]": 1})
    grown = _cast(net, marking, "Grow", "Ghost [-1]")
    assert grown["bf:opponent:Ghost"] == 1 and not grown.get("bf:opponent:Ghost [-1]")
    assert not grown.get("ctr:opponent:Ghost [-1]") and not grown.get("boost:opponent:Ghost [-1]")
    returned = _cast(net, grown, "Wither", "Ghost")
    assert returned["new:opponent:Ghost [-1]"] == 1 and returned["creaturesDied:opponent"] == 1


def test_the_engine_shows_a_returned_creature_with_its_counter() -> None:
    net = _net()
    ghost = {"instanceId": "g1", "controller": "p2", "owner": "p2", "definition": GHOST, "counters": {"-1/-1": 1}}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": []},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": [ghost]}],
                   "activePlayer": 0, "step": "precombatMain"}
    read = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert read["bf:opponent:Ghost [-1]"] == 1 and not read.get("mctr:opponent:Ghost [-1]")
