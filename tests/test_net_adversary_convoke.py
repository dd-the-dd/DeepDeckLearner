"""The follower casts a convoke spell with the creatures its plan taps: the Engine's cast option
with as many convoked creatures (`convokeCount`), those creatures among its sources; the Engine
pays the rest."""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

SELF = {"kind": "self"}
GATHER: dict[str, Any] = {  # convoke; draw three cards
    "name": "Gather", "typeLine": "Sorcery", "manaCost": "{3}{G}{G}", "rules": [
        {"kind": "keywordAbility", "ability": {"kind": "convoke"}, "source": SELF},
        {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 3},
                                                              "player": {"kind": "controllerOf", "object": SELF}}]}]}
ELF: dict[str, Any] = {"name": "Elf", "typeLine": "Creature — Elf", "manaCost": "{G}", "power": "1",
                       "toughness": "1", "rules": []}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}
ME, THEM = "seat-1", "seat-2"
OX: dict[str, Any] = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{1}{W}", "power": "2",
                      "toughness": "2", "rules": []}


class Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.choose(decision.actions[0])


def _decision(options: list[tuple[str, list[str]]]) -> Decision:
    cards = {"e1": ELF, "e2": ELF, "x1": OX}
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "g1", "definition": GATHER}],
                        "battlefield": [{"instanceId": i, "controller": ME, "owner": ME, "definition": d}
                                        for i, d in cards.items()], "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    actions = [{"id": oid, "kind": "castSpell", "cardInstanceId": "g1", "label": "Cast Gather",
                "decisions": {"convokeCount": len(sources), "convokeSources": sources} if sources else {}}
               for oid, sources in options]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": actions, "playerId": ME}, Game(raw, ME))


def test_the_cast_option_convokes_the_creatures_the_plan_taps() -> None:
    net = build_petri_net([GATHER, ELF, OX, FOREST], [ELF])
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("mana:me:Forest:type:G"), Step("convoke:me:Elf:G@bf"), Step("convoke:me:Elf@bf"),
            Step("cast:me:Gather")]
    agent._paying = None
    step = agent._first_action(net, plan)
    assert step is not None and step.transition == "cast:me:Gather"
    decision = _decision([("plain", []), ("one", ["e1"]), ("ox", ["x1", "e1"]), ("elves", ["e1", "e2"])])
    assert [a.id for a in agent._matching(decision, net, step)] == ["elves"]
    # the Engine offers no cast with two: a mismatch is counted, the plan's cast still matched
    decision = _decision([("plain", []), ("one", ["e1"])])
    assert agent._matching(decision, net, step)
    assert agent.counters["line.convokeMismatch"] == 1
