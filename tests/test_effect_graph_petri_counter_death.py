""""Whenever a creature with a -1/-1 counter on it dies" reads the counters a creature kind has,
from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
YOU = {"kind": "controllerOf", "object": SELF}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
SEER: dict[str, Any] = {  # whenever a creature with a -1/-1 counter dies, draw; {B}: -1/-1 counter on target creature
    "name": "Seer", "typeLine": "Creature — God", "manaCost": "{2}{B}", "power": "2", "toughness": "2", "rules": [
        {"kind": "triggeredAbility", "source": SELF,
         "event": {"kind": "permanentDied", "where": {"kind": "and", "operands": [
             CREATURE, {"kind": "hasCounter", "counter": "-1/-1"}]}},
         "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}]},
        {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{B}"}],
         "declaration": {"kind": "castingDeclaration", "decisions": [
             {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
              "candidates": {"kind": "permanents", "where": CREATURE, "excludeSource": True}}]},
         "effects": [{"kind": "putCounters", "counter": "-1/-1", "count": {"kind": "integer", "value": 1},
                      "permanent": {"kind": "chosenTarget", "id": "target"}}]}]}
SMITE: dict[str, Any] = {  # destroy target creature
    "name": "Smite", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"id": "target", "kind": "chosenTarget"}}]}]}


def _net() -> Any:
    return build_petri_net([SEER] * 10 + [WOLF] * 10, [SMITE] * 20)


def _marking(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:me:Wolf": 1, "bf:me:Seer": 1, "creatures:me": 2, "perms:me": 2, "hand:opponent": 1,
                    "hand:opponent:Smite": 1, "mana:opponent": 1, "mana:opponent:B": 1,
                    "window:instant:opponent": 1, **tokens})
    return marking


def test_a_creature_with_a_minus_counter_dying_fires_the_watcher_and_its_counters_go_with_it() -> None:
    net = _net()
    smite = next(t for t in net.transitions if t.startswith("cast:opponent:Smite@Wolf"))
    countered = net.fire(_marking(net, **{"mctr:me:Wolf": 1}), smite)
    assert countered["trig:me:Seer:0"] == 1
    assert not net.settle(countered).get("mctr:me:Wolf")  # no creature of the kind left
    assert not net.fire(_marking(net), smite).get("trig:me:Seer:0")  # no counter on it


def test_putting_a_minus_counter_and_reading_one_count_it_on_the_kind() -> None:
    net = _net()
    put = next(t for t in net.transitions.values() if t.id.startswith("act:me:Seer:1#me:Wolf"))
    assert any(p == "mctr:me:Wolf" for p, _ in put.outputs)
    wolf = {"instanceId": "w1", "controller": "p1", "owner": "p1", "definition": WOLF, "counters": {"-1/-1": 2}}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [wolf]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    assert marking_from_decision(net, {"playerId": "p1", "observation": observation})["mctr:me:Wolf"] == 2
