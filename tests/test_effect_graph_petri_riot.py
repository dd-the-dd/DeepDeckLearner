"""Riot, read from hand-built Engine IR: a creature enters with a +1/+1 counter or haste, its
controller's choice, whether the card prints it or a permanent grants it; a ready one uses its
{T} ability at once. And "sacrifice another creature" may take another copy of the card."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
NONTOKEN = {"kind": "and", "operands": [{"kind": "not", "operand": {"kind": "isToken"}}, CREATURE]}
RAVE: dict[str, Any] = {  # nontoken creatures you control have riot
    "name": "Rave", "typeLine": "Enchantment", "manaCost": "{R}{G}", "rules": [{
        "kind": "staticAbility", "source": SELF,
        "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
        "modifiers": [{"kind": "grantKeyword", "keyword": "riot",
                       "objects": {"kind": "permanents", "controller": YOU, "where": NONTOKEN}}]}]}
SEER: dict[str, Any] = {  # {T}, sacrifice another creature: draw a card
    "name": "Seer", "typeLine": "Creature — Human", "manaCost": "{B}", "power": "1", "toughness": "2", "rules": [{
        "kind": "activatedAbility", "source": SELF,
        "costs": [{"kind": "tap", "object": SELF},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost:0"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseObjects", "id": "cost", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
             "candidates": {"kind": "permanents", "controller": YOU, "excludeSource": True, "where": CREATURE}}]},
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}]}]}
BOAR: dict[str, Any] = {  # riot
    "name": "Boar", "typeLine": "Creature — Boar", "manaCost": "{G}", "power": "2", "toughness": "2", "rules": [{
        "kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
        "decisions": [{"id": "riotChoice", "kind": "chooseOption", "options": ["+1/+1 counter", "haste"]}],
        "replacement": [{"kind": "applyRiotChoice", "decisionId": "riotChoice"}]}]}
WOLF: dict[str, Any] = {  # undying
    "name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{G}", "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "undying"}, "source": SELF}]}
SWAMP: dict[str, Any] = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "rules": []}


def _net() -> Any:
    return build_petri_net([RAVE] + [SEER] * 4 + [BOAR] * 4 + [WOLF] * 4 + [SWAMP] * 8, [BOAR] * 4 + [SWAMP] * 8)


def _hand(net: Any, card: str, color: str, **more: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, f"hand:me:{card}": 1, "mana:me": 1, f"mana:me:{color}": 1, "lib:me": 5,
                    "libSize:me": 5, **more})
    return marking


def test_granted_riot_gives_haste_or_a_counter_while_its_source_is_there() -> None:
    net = _net()
    bare = _hand(net, "Seer", "B")
    assert [t.id for t in net.enabled_transitions(bare) if t.kind == "cast"] == ["cast:me:Seer"]
    there = _hand(net, "Seer", "B", **{"bf:me:Rave": 1, "perms:me": 1})
    assert sorted(t.id for t in net.enabled_transitions(there) if t.kind == "cast") == \
        ["cast:me:Seer~haste", "cast:me:Seer~plus1"]
    assert net.fire(there, "cast:me:Seer~haste")["bf:me:Seer"] == 1
    counted = net.fire(there, "cast:me:Seer~plus1")
    assert counted["new:me:Seer [1]"] == 1 and not counted.get("bf:me:Seer")
    assert (net.kinds[("me", "Seer [1]")]["power"], net.kinds[("me", "Seer [1]")]["toughness"]) == (2, 3)


def test_a_creature_given_haste_by_riot_uses_its_tap_ability_at_once() -> None:
    net = _net()
    marking = _hand(net, "Seer", "B", **{"bf:me:Rave": 1, "tapped:me:Seer": 1, "creatures:me": 1, "perms:me": 2})
    ready = net.settle(net.fire(marking, "cast:me:Seer~haste"))
    # it sacrifices "another creature": the other copy, tapped
    after = net.fire(ready, "act:me:Seer:0~Seer@tapped")
    assert after["gy:me:Seer"] == 1 and after["drawReq:me"] == 1 and after["creatures:me"] == 1
    assert after["tapped:me:Seer"] == 1


def test_a_creature_alone_is_not_another_creature_and_one_with_a_counter_keeps_its_ability() -> None:
    net = _net()
    marking = _hand(net, "Swamp", "B", **{"bf:me:Seer": 1, "creatures:me": 1, "perms:me": 1})
    assert not [t.id for t in net.enabled_transitions(marking) if t.kind == "activate"]
    marking.update({"bf:me:Seer": 0, "bf:me:Seer [1]": 1, "tapped:me:Seer": 1, "creatures:me": 2, "perms:me": 2})
    acts = [t.id for t in net.enabled_transitions(marking) if t.kind == "activate"]
    assert acts == ["act:me:Seer:0~Seer@tapped^Seer [1]"]
    after = net.fire(marking, acts[0])
    assert after["tapped:me:Seer [1]"] == 1 and after["gy:me:Seer"] == 1 and not after.get("tapped:me:Seer")


def test_a_source_that_does_not_tap_needs_a_second_copy_to_sacrifice() -> None:
    ability = {**SEER["rules"][0], "costs": SEER["rules"][0]["costs"][1:]}
    net = build_petri_net([{**SEER, "rules": [ability]}] * 4 + [SWAMP] * 8, [SWAMP] * 8)
    marking = _hand(net, "Swamp", "B", **{"bf:me:Seer": 1, "creatures:me": 1, "perms:me": 1})
    assert not [t.id for t in net.enabled_transitions(marking) if t.kind == "activate"]
    marking.update({"bf:me:Seer": 2, "creatures:me": 2, "perms:me": 2})
    after = net.fire(marking, "act:me:Seer:0~Seer")
    assert after["bf:me:Seer"] == 1 and after["gy:me:Seer"] == 1


def test_printed_riot_is_a_choice_of_each_player_and_adds_to_a_granted_one() -> None:
    net = _net()
    alone = _hand(net, "Boar", "G")
    assert sorted(t.id for t in net.enabled_transitions(alone) if t.kind == "cast") == \
        ["cast:me:Boar~haste", "cast:me:Boar~plus1"]
    both = _hand(net, "Boar", "G", **{"bf:me:Rave": 1, "perms:me": 1})
    reached = [net.fire(both, t) for t in net.enabled_transitions(both) if t.kind == "cast"]
    assert sorted(p for m in reached for p, v in m.items() if ":me:Boar" in p and v > 0) == \
        ["bf:me:Boar", "bf:me:Boar [1]", "new:me:Boar [2]"]
    assert {"cast:opponent:Boar~haste", "cast:opponent:Boar~plus1"} <= set(net.transitions)


def test_a_creature_that_returns_with_riot_chooses_again() -> None:
    net = _net()
    marking = _hand(net, "Swamp", "B", **{"bf:me:Rave": 1, "perms:me": 1, "trig:me:Wolf:undying": 1, "gy:me": 1,
                                          "gy:me:Wolf": 1, "there:me:Wolf:undying": 1})
    returns = {t.id: net.fire(marking, t) for t in net.enabled_transitions(marking) if t.kind == "trigger"}
    assert returns["trigger:me:Wolf:undying~haste"]["bf:me:Wolf [1]"] == 1
    assert returns["trigger:me:Wolf:undying~plus1"]["new:me:Wolf [2]"] == 1 and len(returns) == 2


def test_the_position_reader_places_a_creature_as_its_riot_choice_left_it() -> None:
    net = _net()
    hasty = {**SEER, "rules": [*SEER["rules"], {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "haste"}}]}
    board = [{"definition": hasty, "instanceId": "s1", "summoningSick": True},
             {"definition": SEER, "instanceId": "s2", "summoningSick": True, "counters": {"+1/+1": 1}}]
    players = [{"id": "p1", "life": 20, "library": [{}] * 9, "hand": [], "graveyard": [], "exile": [], "battlefield": board},
               {"id": "p2", "life": 20, "library": [{}] * 9, "hand": [], "graveyard": [], "battlefield": []}]
    read = marking_from_decision(net, {"playerId": "p1", "observation": {
        "players": players, "activePlayer": 0, "turnNumber": 3, "step": "main1"}})
    assert read["bf:me:Seer"] == 1 and read["new:me:Seer [1]"] == 1
