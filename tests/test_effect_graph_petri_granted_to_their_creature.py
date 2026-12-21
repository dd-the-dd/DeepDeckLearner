"""An activated ability a spell grants a target creature until end of turn, on another
player's creature: that player activates it (CR 113.6), from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
GIFT: dict[str, Any] = {"name": "Gift", "typeLine": "Instant", "manaCost": "{U}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE}}]},
    "effects": [{"kind": "grantAbility", "object": {"kind": "chosenTarget", "id": "targetPermanent"},
                 "duration": {"kind": "untilEndOfCurrentTurn"}, "ability": {
                     "kind": "activatedAbility", "source": {"kind": "self"},
                     "costs": [{"kind": "tap", "object": {"kind": "self"}}],
                     "declaration": {"kind": "castingDeclaration", "decisions": [
                         {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                          "candidates": {"kind": "permanents",
                                         "where": {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}}}]},
                     "effects": [{"kind": "returnToOwnersHand",
                                  "object": {"kind": "chosenTarget", "id": "targetPermanent"}}]}}]}]}


def creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}


def test_their_creature_given_the_ability_lets_them_bounce_mine() -> None:
    net = build_petri_net([GIFT] * 5 + [creature("Wolf")] * 5, [creature("Bear")] * 10)
    assert "cast:me:Gift@granted:Bear:theirs" in net.transitions and "cast:me:Gift@granted:Wolf" in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Gift": 1, "mana:me": 1, "mana:me:U": 1, "bf:me:Wolf": 1,
                    "creatures:me": 1, "perms:me": 1, "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    after = net.settle(net.fire(marking, "cast:me:Gift@granted:Bear:theirs"))
    bounce = next(tid for tid in net.transitions if tid.startswith("act:opponent:Gift:granted:0")
                  and "Wolf" in tid and tid.endswith("@by:Bear") and net.enabled(after, net.transitions[tid]))
    done = net.settle(net.fire(after, bounce))
    assert done.get("hand:me:Wolf") == 1 and not done.get("bf:me:Wolf") and done.get("tapped:opponent:Bear") == 1
