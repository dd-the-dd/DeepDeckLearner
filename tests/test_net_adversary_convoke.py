"""The follower casts a convoke spell with the creatures its plan taps: the Engine's cast option
with as many convoked creatures (`convokeCount`), those creatures among its sources; the Engine
pays the rest."""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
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


def _engine_decision(options: list[tuple[str, list[str], list[tuple[str, str]]]]) -> Decision:
    """A priority decision shaped like the Engine's convoke casts: one option per declaration,
    each naming the creatures it taps (`convokeSources`, `convokeCount`) and the mana it taps
    for the rest (`manaPayment`), all of them among its `paymentSources`."""
    cards = {"e1": ELF, "e2": ELF, "e3": ELF, "x1": OX, "f1": FOREST, "f2": FOREST}
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "g1", "definition": GATHER}],
                        "battlefield": [{"instanceId": i, "controller": ME, "owner": ME, "definition": d,
                                         "tapped": False, "summoningSick": False} for i, d in cards.items()],
                        "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    actions = [{"id": oid, "kind": "castSpell", "cardInstanceId": "g1", "playerId": ME,
                "label": f"Cast Gather with convoke {len(sources)} creature(s) from hand",
                "decisions": {"castSourceZone": "hand", "convokeCount": len(sources), "convokeSources": sources,
                              "manaPayment": [{"sourceId": s, "mana": [c], "lifePaid": 0, "ruleIndex": None,
                                               "sacrificesSource": False} for s, c in paid],
                              "withoutPayingManaCost": False},
                "paymentSources": [s for s, _ in paid] + sources}
               for oid, sources, paid in options]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": actions, "playerId": ME}, Game(raw, ME))


def test_the_nets_convoke_payment_is_the_cast_option_the_follower_answers() -> None:
    net = build_petri_net([GATHER, ELF, ELF, ELF, OX, FOREST, FOREST], [ELF])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Gather": 1, "bf:me:Forest": 2, "lands:me": 2,
                    "bf:me:Elf": 3, "bf:me:Ox": 1, "creatures:me": 4, "perms:me": 6})
    cast = net.transitions["cast:me:Gather"]
    payment = Mover(net, "me", relevant=None, own_turn_moves=True).with_mana(marking, cast)
    assert payment
    plan = [*payment, Step(cast.id)]
    creatures = sorted(str(net.transitions[s.transition].card) for s in payment if s.transition.startswith("convoke:"))
    lands = sorted(str(net.transitions[s.transition].card) for s in payment if s.transition.startswith("mana:"))
    assert len(creatures) + len(lands) == 5  # each tapped creature pays one mana of {3}{G}{G}
    agent = AdversarialPlannerAgent(Stub())
    agent._paying = None
    step = agent._first_action(net, plan)
    assert step is not None and step.transition == cast.id
    names = {"e1": "Elf", "e2": "Elf", "e3": "Elf", "x1": "Ox"}
    ids = {"Elf": ["e1", "e2", "e3"], "Ox": ["x1"]}
    sources = [ids[c].pop(0) for c in creatures]
    assert len(sources) == 3 and len(lands) == 2  # the lands for {G}{G}, three creatures for {3}
    forests = [("f1", "G"), ("f2", "G")]
    spare = next(x for x in names if x not in sources)
    swap = next(i for i, s in enumerate(sources) if names[s] != names[spare])
    decision = _engine_decision([
        ("fewer", sources[1:], [*forests, ("f1", "G")]),
        ("other creature", [spare if i == swap else s for i, s in enumerate(sources)], forests),
        ("other mana", sources, forests[:1]),
        ("planned", sources, forests),
    ])
    matched = agent._matching(decision, net, step)
    assert [a.id for a in matched] == ["planned"]
    chosen = matched[0].raw["decisions"]
    assert sorted(decision.game.card(i).name for i in chosen["convokeSources"]) == creatures  # type: ignore[union-attr]
    assert sorted(decision.game.card(p["sourceId"]).name for p in chosen["manaPayment"]) == lands  # type: ignore[union-attr]
    assert not agent.counters["line.convokeMismatch"] and not agent.counters["line.convokeSources"]


def test_a_move_matched_outside_the_plan_keeps_every_convoke_option() -> None:
    # a refused-move check matches the cast with no planned payment: no count is assumed
    net = build_petri_net([GATHER, ELF, OX, FOREST], [ELF])
    agent = AdversarialPlannerAgent(Stub())
    decision = _decision([("one", ["e1"]), ("elves", ["e1", "e2"])])
    assert [a.id for a in agent._matching(decision, net, Step("cast:me:Gather"))] == ["one", "elves"]
    assert not agent.counters["line.convokeMismatch"]
