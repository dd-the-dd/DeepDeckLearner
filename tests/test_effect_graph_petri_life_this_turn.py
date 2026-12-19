"""Life lost this turn, and an Aura that only restricts its creature, read from hand-built IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
MARTYR: dict[str, Any] = {  # sacrifice it: gain life equal to the life you lost this turn
    "name": "Martyr", "typeLine": "Creature — Cleric", "manaCost": "{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "gainLife", "player": CONTROLLER,
                            "amount": {"kind": "countEventsThisTurn", "event": "lifeLost", "measure": "amount",
                                       "player": CONTROLLER, "where": None}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
SHACKLE: dict[str, Any] = {  # Aura: enchanted creature can't attack or block
    "name": "Shackle", "typeLine": "Enchantment — Aura", "manaCost": "{1}{W}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
              {"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "grantKeyword", "keyword": "cantBlock",
                              "objects": {"kind": "attachedPermanent", "attachment": SELF}}]}]}
BANISH: dict[str, Any] = {"name": "Banish", "typeLine": "Instant", "manaCost": "{1}{W}",
                          "rules": [{"kind": "spellAbility", "source": SELF,
                                     "declaration": {"kind": "castingDeclaration", "decisions": [
                                         {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1,
                                          "maximum": 1, "candidates": {"kind": "permanents", "where": CREATURE}}]},
                                     "effects": [{"kind": "exilePermanent", "permanent": TARGET}]}]}


def test_life_lost_this_turn_counts_from_the_turn_start_and_the_read() -> None:
    net = build_petri_net([BEAR] * 20, [MARTYR] * 20)
    gain = dict(net.transitions["act:opponent:Martyr:0"].outputs)["lifeGained:opponent"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"lifeLost:opponent": 3})
    assert gain.value(marking) == 3  # lost since the read, this turn
    marking["lostAtTurn:opponent"] = -2  # and 2 more before the read
    assert gain.value(marking) == 5
    marking.update({"lifeLost:opponent": 3, "lostAtTurn:opponent": 3})  # all of it on an earlier turn
    assert gain.value(marking) == 0


def test_the_reader_counts_the_life_lost_before_it_this_turn() -> None:
    net = build_petri_net([BEAR] * 20, [MARTYR] * 20)
    events = [{"kind": "damageDealt", "playerId": "p2", "turnNumber": 3, "detail": {"amount": 2, "combat": True}},
              {"kind": "lifeLost", "playerId": "p2", "turnNumber": 3, "detail": {"amount": 1}},
              {"kind": "lifeLost", "playerId": "p2", "turnNumber": 2, "detail": {"amount": 5}},
              {"kind": "damageDealt", "playerId": "p2", "turnNumber": 3, "cardInstanceId": "c", "detail": {"amount": 4}}]
    observation = {"turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "events": events,
                   "players": [{"id": "p1", "life": 20, "battlefield": [], "hand": [], "graveyard": [], "library": []},
                               {"id": "p2", "life": 17, "battlefield": [], "hand": [], "graveyard": [], "library": []}]}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("lostAtTurn:opponent") == -3


def test_an_aura_that_only_restricts_falls_with_its_creature() -> None:
    net = build_petri_net([SHACKLE] * 10 + [BANISH] * 10, [BEAR] * 20)
    place = "enchants:me:Shackle:opponent:Bear"
    assert place in net.places
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1, "bf:me:Shackle": 1,
                    "perms:me": 1, place: 1, "hand:me:Banish": 1, "hand:me": 1, "mana:me": 2, "mana:me:W": 1})
    banish = next(t for t in net.transitions if t.startswith("cast:me:Banish@Bear") and "~" not in t)
    after = net.settle(net.fire(net.settle(marking), banish))
    assert not after.get("bf:me:Shackle") and after.get("gy:me") == 2  # Banish and the Aura
