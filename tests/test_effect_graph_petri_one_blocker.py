""""Can't be blocked by more than one creature", on itself or given to creatures with a +1/+1 counter."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
# it can't be blocked by more than one creature; nor can each creature you control with a +1/+1 counter
BRUTE: dict[str, Any] = {
    "name": "Brute", "typeLine": "Creature — Ogre", "manaCost": "{3}{G}", "power": "3", "toughness": "3",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [
        {"kind": "grantKeyword", "keyword": "maxOneBlocker", "objects": SELF}]},
              {"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [
                  {"kind": "grantKeyword", "keyword": "maxOneBlocker", "objects": {
                      "kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF},
                      "where": {"kind": "and", "operands": [{"kind": "cardTypeContains", "value": "Creature"},
                                                            {"kind": "hasCounter", "counter": "+1/+1"}]}}}]}]}


def test_a_creature_that_cant_be_blocked_by_more_than_one_has_no_helper_block() -> None:
    net = build_petri_net([BRUTE] * 10 + [BEAR] * 10, [BEAR] * 20)
    assert "maxOneBlocker" in net.kinds[("me", "Brute")]["keywords"]
    assert "block:me:Brute:opponent:Bear" in net.transitions
    assert "block:me:Brute:opponent:Bear#help" not in net.transitions


def test_a_creature_with_a_counter_cant_be_blocked_by_more_than_one_while_the_source_is_there() -> None:
    net = build_petri_net([BRUTE] * 10 + [BEAR] * 10, [BEAR] * 20)
    helper = net.transitions["block:me:Bear:opponent:Bear#help"]
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({"bf:opponent:Bear": 2, "blockedKind:me:Bear": 1, "ctr:me:Bear": 1, "bf:me:Brute": 1})
    marking.update({k: 1 for k, _ in helper.reads if k.startswith("phase:")})
    assert not net.enabled(marking, helper)
    assert net.enabled({**marking, "ctr:me:Bear": 0}, helper)  # no counter
    assert net.enabled({**marking, "bf:me:Brute": 0}, helper)  # the source is gone


def test_the_reader_counts_a_kinds_counters() -> None:
    net = build_petri_net([BRUTE] * 10 + [BEAR] * 10, [BEAR] * 20)
    bear = {"instanceId": "b1", "controller": "p1", "owner": "p1", "counters": {"+1/+1": 2}, "definition": BEAR}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [bear]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    assert marking_from_decision(net, {"playerId": "p1", "observation": observation})["ctr:me:Bear"] == 2
