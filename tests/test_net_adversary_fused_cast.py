"""A split card's fused cast (CR 702.102): the net casts it with the first half's target and picks
each later half's right after, while the Engine asks for them all with the cast. The follower takes
the Engine's fused option that aims every half where the plan does."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
FUSE = {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "fuse"}}
BODY = {"kind": "chosenTarget", "id": "targetPermanent"}
CREATURES = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}


def _half(name: str, cost: str, target: str, candidates: dict[str, Any], effects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": effects,
         "declaration": {"kind": "castingDeclaration", "decisions": [
             {"kind": "chooseTargets", "id": target, "minimum": 1, "maximum": 1, "candidates": candidates}]}}, FUSE]}


DULL = _half("Dull", "{U}", "targetPermanent", CREATURES, [
    {"kind": "installLoseAllAbilities", "object": BODY, "duration": UNTIL_EOT},
    {"kind": "setColors", "object": BODY, "colors": ["R"], "duration": UNTIL_EOT},
    {"kind": "setBasePowerToughness", "object": BODY, "duration": UNTIL_EOT,
     "power": {"kind": "integer", "value": 0}, "toughness": {"kind": "integer", "value": 1}}])
STING = _half("Sting", "{R}", "targetDamageable", {"kind": "anyTarget"}, [
    {"kind": "dealDamage", "amount": {"kind": "integer", "value": 2}, "source": SELF,
     "recipient": {"kind": "chosenTarget", "id": "targetDamageable"}}])
SPLIT = {"name": "Dull // Sting", "typeLine": "Instant // Instant", "manaCost": "{U} // {R}",
         "rules": [{"kind": "rulesMarker", "splitFaces": [DULL, STING]}]}


def _creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}


BEAR, WOLF = _creature("Bear"), _creature("Wolf")
NET = build_petri_net([SPLIT, BEAR], [BEAR, WOLF])
CAST = "cast:me:Dull // Sting (fused)@Bear"
STINGS = "trigger:me:Dull // Sting (fused):fuse1"
FIELD = {"mine": (ME, BEAR), "bear1": (THEM, BEAR), "bear2": (THEM, BEAR), "wolf": (THEM, WOLF)}


def _decision() -> Decision:
    """Every cast of the card the Engine offers: each half alone, then both, a player first."""
    def option(id_: str, label: str, **decisions: Any) -> dict[str, Any]:
        return {"id": id_, "kind": "castSpell", "cardInstanceId": "s1", "label": f"Cast {label} from hand",
                "decisions": {"castSourceZone": "hand", **decisions}}

    creatures = {i: [{"permanent": {"instanceId": i}}] for i in FIELD}
    anything = {**{p: [{"player": {"playerId": p}}] for p in (ME, THEM)}, **creatures}
    options = [option(f"dull-{i}", "Dull", targetPermanent=v, splitFaceIndex=0) for i, v in creatures.items()]
    options += [option(f"sting-{i}", "Sting", targetDamageable=v, splitFaceIndex=1) for i, v in anything.items()]
    options += [option(f"{i}+{j}", "Dull // Sting", fused=True, **{"fuse0:targetPermanent": v, "fuse1:targetDamageable": w})
                for i, v in creatures.items() for j, w in anything.items()]

    def field(player: str) -> list[dict[str, Any]]:
        return [{"instanceId": i, "controller": p, "owner": p, "definition": d} for i, (p, d) in FIELD.items() if p == player]

    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": ME, "life": 20, "library": [], "graveyard": [], "battlefield": field(ME),
         "hand": [{"instanceId": "s1", "owner": ME, "definition": SPLIT}]},
        {"id": THEM, "life": 20, "libraryCount": 9, "handCount": 0, "battlefield": field(THEM), "graveyard": []}]}
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(game, ME))


def _matched(*plan: str) -> set[str]:
    agent = AdversarialPlannerAgent(Agent())
    steps = [Step(t) for t in (*plan, "pass:me:main1")]
    assert all(s.transition in NET.transitions for s in steps)
    step = agent._first_action(NET, steps)
    assert step is steps[0]
    return {a.id for a in agent._matching(_decision(), NET, step)}


@pytest.mark.parametrize(("second", "expected"), [
    ("@Wolf", {"bear1+wolf", "bear2+wolf"}),  # another creature of theirs
    ("@Bear+blank:R:0/1", {"bear1+bear1", "bear2+bear2"}),  # the creature the first half changed
    ("@Bear", {"bear1+bear2", "bear2+bear1"}),  # another copy of it, on their side
    ("", {f"bear1+{THEM}", f"bear2+{THEM}"}),  # the opponent
])
def test_a_fused_cast_aims_each_half_where_the_plan_does(second: str, expected: set[str]) -> None:
    assert _matched(CAST, STINGS + second) == expected


def test_a_half_cast_alone_is_not_the_fused_cast() -> None:
    assert _matched("cast:me:Dull@Wolf") == {"dull-wolf"}
    assert _matched("cast:me:Sting@Wolf") == {"sting-wolf"}
