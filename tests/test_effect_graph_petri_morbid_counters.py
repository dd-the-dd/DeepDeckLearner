""""Put a +1/+1 counter on target creature; if a creature died this turn, three instead" puts
the counters of the branch that applies, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "target"}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def counters(n: int) -> list[dict[str, Any]]:
    return [{"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": n}, "permanent": TARGET}]


HUNGER: dict[str, Any] = {
    "name": "Hunger", "typeLine": "Instant", "manaCost": "{G}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "conditional", "then": counters(3), "else": counters(1), "condition": {
            "kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1},
            "left": {"kind": "countEventsThisTurn", "event": "permanentDied", "where": CREATURE}}}]}]}


def _marking(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Hunger": 1,
                    "mana:me": 1, "mana:me:G": 1, "window:instant:me": 1, **tokens})
    return marking


def test_the_counters_of_the_branch_that_applies_and_not_both() -> None:
    net = build_petri_net([HUNGER] * 10 + [WOLF] * 10, [WOLF] * 20)
    without = net.fire(_marking(net), "cast:me:Hunger:else#me:Wolf")
    assert without["boost:me:Wolf"] == 1 and without["tough:me:Wolf"] == 1
    assert not net.enabled(_marking(net), net.transitions["cast:me:Hunger:then#me:Wolf"])
    died = _marking(net, **{"creaturesDied:opponent": 1})  # any player's creature counts
    assert not net.enabled(died, net.transitions["cast:me:Hunger:else#me:Wolf"])
    assert net.fire(died, "cast:me:Hunger:then#me:Wolf")["boost:me:Wolf"] == 3


def test_a_death_counts_and_the_reader_reads_this_turns_deaths() -> None:
    net = build_petri_net([HUNGER] * 10 + [WOLF] * 10, [WOLF] * 20)
    assert any(p == "creaturesDied:opponent" for t in net.transitions.values() if t.kind == "die"
               for p, _ in t.outputs)
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": []},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain", "turnNumber": 3, "events": [
                       {"kind": "permanentDied", "playerId": "p2", "turnNumber": 3, "detail": {"wasCreature": True}},
                       {"kind": "permanentDied", "playerId": "p1", "turnNumber": 2, "detail": {"wasCreature": True}}]}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["creaturesDied:opponent"] == 1 and not marking.get("creaturesDied:me")
