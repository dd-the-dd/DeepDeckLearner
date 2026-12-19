"""An activated ability a spell grants a creature until end of turn, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
KNACK: dict[str, Any] = {  # target creature gains "{T}: return target nonland permanent to its owner's hand"
    "name": "Knack", "typeLine": "Instant", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "grantAbility", "object": {"kind": "chosenTarget", "id": "targetPermanent"},
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "ability": {"kind": "activatedAbility", "source": SELF,
                                        "costs": [{"kind": "tap", "object": SELF}],
                                        "declaration": {"kind": "castingDeclaration", "decisions": [
                                            {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1,
                                             "maximum": 1, "candidates": {"kind": "permanents", "where": {
                                                 "kind": "not", "operand": {"kind": "cardTypeContains",
                                                                            "value": "Land"}}}}]},
                                        "effects": [{"kind": "returnToOwnersHand",
                                                     "object": {"kind": "chosenTarget", "id": "targetPermanent"}}]}}]}],
}


def test_a_granted_ability_is_activated_by_the_creature_it_was_granted_to() -> None:
    net = build_petri_net([KNACK] * 10 + [BEAR] * 10, [WOLF] * 20)
    assert not any(t.id == "cast:me:Knack" for t in net.transitions.values())  # it needs a target
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Knack": 1,
                    "mana:me": 1, "mana:me:U": 1, "bf:opponent:Wolf": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    assert not net.enabled(marking, net.transitions["act:me:Knack:granted:0:0@Wolf@by:Bear"])
    marking = net.settle(net.fire(marking, "cast:me:Knack@granted:Bear"))
    assert marking["granted:me:Knack:granted:0:Bear"] == 1
    marking = net.settle(net.fire(marking, "act:me:Knack:granted:0:0@Wolf@by:Bear"))
    assert marking["tapped:me:Bear"] == 1 and not marking.get("bf:me:Bear")
    assert marking["hand:opponent:Wolf"] == 1 and not marking.get("bf:opponent:Wolf")
    assert not marking.get("granted:me:Knack:granted:0:Bear")  # used up


def test_a_granted_ability_ends_with_the_turn() -> None:
    net = build_petri_net([KNACK] * 10 + [BEAR] * 10, [WOLF] * 20)
    cleanup = [t for t in net.transitions.values() if "granted:me:Knack:granted:0:Bear" in t.resets]
    assert cleanup and all(t.kind != "cast" for t in cleanup)


def test_the_reader_reads_a_grant_made_this_turn_and_not_yet_used() -> None:
    net = build_petri_net([KNACK] * 10 + [BEAR] * 10, [WOLF] * 20)
    granted = {**KNACK["rules"][0]["effects"][0]["ability"], "temporaryUntilTurn": 3}
    bear = {"instanceId": "b1", "controller": "p1", "owner": "p1", "definition": BEAR}
    events = [{"kind": "abilityGranted", "cardInstanceId": "b1", "turnNumber": 3, "sequence": 5,
               "detail": {"ability": granted}}]
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [bear]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain", "turnNumber": 3, "events": events}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("granted:me:Knack:granted:0:Bear") == 1
    used = [*events, {"kind": "activatedAbilityPutOnStack", "cardInstanceId": "b1", "turnNumber": 3, "sequence": 7}]
    marking = marking_from_decision(net, {"playerId": "p1", "observation": {**observation, "events": used}})
    assert not marking.get("granted:me:Knack:granted:0:Bear")
    earlier = [{**events[0], "turnNumber": 2}]
    marking = marking_from_decision(net, {"playerId": "p1", "observation": {**observation, "events": earlier}})
    assert not marking.get("granted:me:Knack:granted:0:Bear")
