"""Energy and loyalty pay their abilities, read from hand-built Engine IR and an observation: the
reader puts the player's energy in the side's counter pool and a planeswalker's loyalty on it, an
ability that pays N of them takes N once, and a planeswalker with no loyalty left dies."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
TARGET_CREATURE = {"kind": "castingDeclaration", "decisions": [
    {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
     "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}
DESTROY = [{"kind": "destroyPermanent", "permanent": {"id": "targetPermanent", "kind": "chosenTarget"}}]
CHARGER: dict[str, Any] = {  # {T}, pay {E}{E}: destroy target creature
    "name": "Charger", "typeLine": "Creature — Human", "manaCost": "{1}{R}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": SELF, "declaration": TARGET_CREATURE, "effects": DESTROY,
               "costs": [{"kind": "tap", "object": SELF},
                         {"kind": "payPlayerCounters", "counter": "energy", "count": {"kind": "integer", "value": 2},
                          "player": CONTROLLER}]}]}
WALKER: dict[str, Any] = {  # -2: destroy target creature
    "name": "Walker", "typeLine": "Legendary Planeswalker — Someone", "manaCost": "{2}{B}", "loyalty": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF, "declaration": TARGET_CREATURE, "effects": DESTROY,
               "activationCondition": {"kind": "sorceryTiming"},
               "activationLimit": {"kind": "oncePerTurn", "id": "loyaltyAbility"},
               "costs": [{"kind": "payLoyalty", "object": SELF, "amount": {"kind": "integer", "value": -2}}]}]}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def _marking(net: Any, mine: list[dict[str, Any]], energy: int) -> dict[str, float]:
    wolf = {"instanceId": "w1", "controller": "p2", "owner": "p2", "definition": WOLF}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": mine,
                                "counters": {"energy": energy}},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": [wolf]}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    return marking_from_decision(net, {"playerId": "p1", "observation": observation})


def test_energy_pays_an_ability_once() -> None:
    net = build_petri_net([CHARGER] * 20, [WOLF] * 20)
    charger = {"instanceId": "c1", "controller": "p1", "owner": "p1", "definition": CHARGER}
    marking = _marking(net, [charger], energy=3)
    assert marking["counters:me"] == 3
    after = net.settle(net.fire(marking, "act:me:Charger:0@Wolf"))
    assert after["counters:me"] == 1 and after["gy:opponent:Wolf"] == 1


def test_loyalty_pays_a_planeswalker_ability_once() -> None:
    net = build_petri_net([WALKER] * 20, [WOLF] * 20)
    walker = {"instanceId": "p1w", "controller": "p1", "owner": "p1", "definition": WALKER,
              "counters": {"loyalty": 3}}
    marking = _marking(net, [walker], energy=0)
    assert marking["loyalty:me:Walker"] == 3 and not marking.get("counters:me")
    after = net.settle(net.fire(marking, "act:me:Walker:0@Wolf"))
    assert after["loyalty:me:Walker"] == 1 and after["gy:opponent:Wolf"] == 1 and after["bf:me:Walker"] == 1
    assert not any(net.enabled(after, t) for tid, t in net.transitions.items() if tid.startswith("act:me:Walker"))


def test_a_planeswalker_with_no_loyalty_left_dies() -> None:
    net = build_petri_net([WALKER] * 20, [WOLF] * 20)
    walker = {"instanceId": "p1w", "controller": "p1", "owner": "p1", "definition": WALKER,
              "counters": {"loyalty": 2}}
    after = net.settle(net.fire(_marking(net, [walker], energy=0), "act:me:Walker:0@Wolf"))
    assert after["gy:opponent:Wolf"] == 1 and not after.get("bf:me:Walker") and after["gy:me:Walker"] == 1


def test_a_cast_planeswalker_enters_with_its_starting_loyalty() -> None:
    from deepdeck_examples.effect_graph.petri import initial_marking

    marked = {**WALKER, "loyalty": None,
              "rules": [*WALKER["rules"], {"kind": "rulesMarker", "text": "Starting loyalty",
                                           "startingLoyalty": {"kind": "integer", "value": 2}}]}
    unmarked = {**WALKER, "loyalty": None}
    for card, loyalty in ((marked, 2), (unmarked, None)):
        net = build_petri_net([card] * 20, [WOLF] * 20)
        marking = initial_marking(net, active="me", step="main1")
        marking.update({"hand:me": 1, "hand:me:Walker": 1, "mana:me": 3, "mana:me:B": 3})
        after = net.settle(net.fire(marking, "cast:me:Walker"))
        assert after["bf:me:Walker"] == 1 and after.get("loyalty:me:Walker") == loyalty
