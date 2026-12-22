"""Persist, read from hand-built Engine IR (CR 702.79a): a creature that dies without -1/-1 counters
returns with one, as a kind of its own; dying again with it, it stays in the graveyard. A +1/+1
counter put on it cancels its -1/-1 counter (CR 704.5q): it is of its card's kind again, and
persists again."""

from __future__ import annotations

from typing import Any

import pytest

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


SHRINK: dict[str, Any] = {  # put a -1/-1 counter on target creature
    **GROW, "name": "Shrink", "manaCost": "{B}",
    "rules": [{**GROW["rules"][0], "effects": [{**GROW["rules"][0]["effects"][0], "counter": "-1/-1"}]}]}
EATER: dict[str, Any] = {  # whenever another nontoken creature you control dies, you may exile it; if you do, a copy
    "name": "Eater", "typeLine": "Enchantment", "manaCost": "{2}{B}", "rules": [{
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "permanentDied", "player": {"kind": "controllerOf", "object": SELF}, "excludeSource": True,
                  "where": {"kind": "and", "operands": [CREATURE, {"kind": "not", "operand": {"kind": "isToken"}}]}},
        "effects": [{"kind": "optionalAction", "player": {"kind": "controllerOf", "object": SELF},
                     "action": {"kind": "moveCards", "cards": {"kind": "triggeringCard"}, "to": {"kind": "exile"}},
                     "onPerformed": [{"kind": "createTokens", "controller": {"kind": "controllerOf", "object": SELF},
                                      "quantity": {"kind": "integer", "value": 1},
                                      "token": {"kind": "copyOf", "object": {"kind": "triggeringCard"}, "except": [
                                          {"kind": "setBasePowerToughness", "power": {"kind": "integer", "value": 1},
                                           "toughness": {"kind": "integer", "value": 1}}]}}]}]}]}


def _wither_on(net: Any, side: str) -> Any:
    """My Wither on a ready Ghost of `side`."""
    return next(t for _, t in sorted(net.transitions.items()) if t.kind == "cast" and t.card == "Wither"
                and f"bf:{side}:Ghost" in {p for p, _ in t.inputs})


def _keyworded(keyword: str) -> dict[str, Any]:
    return {**GHOST, "rules": [{**GHOST["rules"][0], "ability": {"kind": keyword}}]}


@pytest.mark.parametrize("keyword", ["persist", "undying"])
def test_another_card_of_the_name_does_not_return_in_place_of_the_one_exiled(keyword: str) -> None:
    net = build_petri_net([_keyworded(keyword)] * 10 + [WITHER] * 5 + [EATER] * 5, [GROW] * 20)
    trigger, eats = f"trigger:me:Ghost:{keyword}", "trigger:me:Eater:0@Ghost"
    marking = _marking(net, **{"bf:me:Ghost": 1, "bf:me:Eater": 1, "creatures:me": 1, "perms:me": 2,
                               "gy:me": 1, "gy:me:Ghost": 1})  # an older one is in the graveyard
    died = net.fire(marking, _wither_on(net, "me"))
    assert died["gy:me:Ghost"] == 2 and net.enabled(died, net.transitions[f"{trigger}~ordered"])
    exiled = net.fire(died, eats)
    assert exiled["gy:me:Ghost"] == 1
    assert net.settle(exiled)["gy:me:Ghost"] == 1 and not net.settle(exiled).get(f"trig:me:Ghost:{keyword}")


@pytest.mark.parametrize(("keyword", "counter"), [("persist", SHRINK), ("undying", GROW)])
@pytest.mark.parametrize("side", ["me", "opponent"])
def test_a_counter_an_effect_put_keeps_it_from_returning(keyword: str, counter: dict[str, Any], side: str) -> None:
    ghost, spells = [_keyworded(keyword)] * 10, [WITHER] * 5 + [counter] * 5
    net = build_petri_net(spells + (ghost if side == "me" else []), ghost)
    held = f"{'mctr' if keyword == 'persist' else 'ctr'}:{side}:Ghost"
    assert held in net.places

    def dies(there: int, counters: int) -> float:
        marking = _marking(net, **{f"bf:{side}:Ghost": there, f"creatures:{side}": there, f"perms:{side}": there,
                                   held: counters})
        return next(w.value(marking) for p, w in _wither_on(net, side).outputs if p == f"trig:{side}:Ghost:{keyword}")

    assert dies(1, 0) == 1 and dies(1, 1) == 0
    # one of two has it: which one dies is not known, so the case worse for me is taken
    assert dies(2, 1) == (0 if side == "me" else 1)
