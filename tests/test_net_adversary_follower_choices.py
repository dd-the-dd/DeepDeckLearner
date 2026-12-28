"""The follower plays the moves a proven line needs: a cast for its alternative cost, the cards a
resolving spell has me discard (and its "unless you discard ..." offer), a move above my spell kept
on the stack, and a proliferate choice; the net lets no move of mine come between two discards."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Node
from deepdeck_examples.effect_graph.petri import (
    PRIORITY_MOVES,
    Transition,
    build_petri_net,
    const,
    initial_marking,
)
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "targetPlayer"}


class Stub(Agent):
    """Playbook v2's place: the first legal action."""

    def __init__(self) -> None:
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        self.last_decision_explanation = {"kind": "priority", "reason": "stub"}
        return decision.actions[0]


def _card(name: str, type_line: str = "Instant", cost: str = "{1}", **extra: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": type_line, "manaCost": cost, "power": "1", "toughness": "1", "rules": [],
            **extra}


SPRITE = _card("Sprite", "Creature — Faerie", "{4}{U}")
HEAP, PEBBLE = _card("Heap"), _card("Pebble")
MIRE = _card("Mire", "Basic Land — Swamp", "")
RIDDLE: dict[str, Any] = {  # target player draws three, then discards two unless they discard a land
    "name": "Riddle", "typeLine": "Sorcery", "manaCost": "{2}{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players"}}]},
               "effects": [
                   {"kind": "drawCards", "count": {"kind": "integer", "value": 3}, "player": TARGET},
                   {"kind": "tryPayCost", "id": "unless1", "player": TARGET,
                    "cost": {"kind": "discardCard", "where": {"kind": "cardTypeContains", "value": "Land"}}},
                   {"kind": "conditional", "else": [],
                    "condition": {"kind": "costWasPaid", "decisionId": "unless1", "required": True, "value": False},
                    "then": [{"kind": "discardCards", "count": {"kind": "integer", "value": 2}, "player": TARGET}]}]}],
}
REQUEST = "discardUnless:Riddle@rules[0].effects[2].then[0]:me"


def _instance(instance: str, definition: dict[str, Any], controller: str = ME, **extra: Any) -> dict[str, Any]:
    return {"instanceId": instance, "controller": controller, "owner": controller, "tapped": False,
            "definition": definition, **extra}


def _game(hand: list[dict[str, Any]] = (), battlefield: list[dict[str, Any]] = (),  # type: ignore[assignment]
          theirs: list[dict[str, Any]] = (), stack: list[dict[str, Any]] = (),  # type: ignore[assignment]
          my_counters: dict[str, int] | None = None, their_counters: dict[str, int] | None = None) -> dict[str, Any]:
    return {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": list(stack),
            "players": [{"id": ME, "life": 20, "library": [], "hand": list(hand), "battlefield": list(battlefield),
                         "graveyard": [], "landPlaysRemaining": 1, "counters": my_counters or {}},
                        {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": list(theirs),
                         "graveyard": [], "counters": their_counters or {}}]}


def _decision(kind: str, options: list[dict[str, Any]], game: dict[str, Any], request: str = "d",
              **extra: Any) -> Decision:
    return Decision(request, ME, {"id": request, "kind": kind, "options": options, "playerId": ME, **extra},
                    Game(game, ME))


def _with(net: Any, transition: Transition) -> Any:
    for place, _ in [*transition.inputs, *transition.reads, *transition.outputs]:
        net.place(place, "test", "me")
    net.add(transition)
    return net


# -- an alternative cost ---------------------------------------------------------------------------


def test_an_alternative_cost_cast_maps_only_to_the_option_that_uses_it() -> None:
    net = build_petri_net([SPRITE, MIRE])
    for suffix, provenance in (("", {}), ("@alt0", {}), ("~evoke", {"evoke": True})):
        _with(net, Transition(f"cast:me:Sprite{suffix}", "cast", "me", "Sprite", f"Sprite{suffix}",
                              inputs=[("hand:me:Sprite", const(1))], outputs=[("bf:me:Sprite", const(1))],
                              provenance={"card": "Sprite", **provenance}))
    options = [{"id": "cast:s1:0:0", "kind": "castSpell", "cardInstanceId": "s1", "label": "Pay {4}{U}",
                "decisions": {"castSourceZone": "hand", "useAlternativeCost": False}},
               {"id": "cast:s1:0:1", "kind": "castSpell", "cardInstanceId": "s1", "label": "Use the alternative cost",
                "decisions": {"castSourceZone": "hand", "useAlternativeCost": True, "alternativeCostMode": "evoke"}}]
    decision = _decision("priority", options, _game(hand=[_instance("s1", SPRITE)]))
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision, net, Step("cast:me:Sprite@alt0"))] == ["cast:s1:0:1"]
    assert [a.id for a in agent._matching(decision, net, Step("cast:me:Sprite~evoke"))] == ["cast:s1:0:1"]
    assert [a.id for a in agent._matching(decision, net, Step("cast:me:Sprite"))] == ["cast:s1:0:0"]
    # a mode the move names that no option has: no option, not the hard cast
    _with(net, Transition("cast:me:Sprite@alt1", "cast", "me", "Sprite", "Sprite@alt1",
                          inputs=[("hand:me:Sprite", const(1))], outputs=[("bf:me:Sprite", const(1))],
                          provenance={"card": "Sprite", "alternativeCostMode": "other"}))
    assert agent._matching(decision, net, Step("cast:me:Sprite@alt1")) == []


# -- discards as a spell resolves -------------------------------------------------------------------


def _discarding(plan_cards: list[str], instead: str | None = None) -> tuple[AdversarialPlannerAgent, dict[str, Any]]:
    net = build_petri_net([RIDDLE] * 4 + [HEAP] * 4 + [PEBBLE] * 4 + [MIRE] * 8)
    base = "discard:me@Riddle@rules[0].effects[2].then[0]"
    plan = [Step("cast:me:Riddle^self")]
    plan += [Step(f"{base}:{instead}~instead")] if instead else [Step(f"{base}:{c}") for c in plan_cards]
    plan += [Step("pass:me:main1")]
    assert all(s.transition in net.transitions for s in plan)
    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0]
    hand = [_instance("h1", HEAP), _instance("p1", PEBBLE), _instance("m1", MIRE)]
    return agent, _game(hand=hand)


SOURCE = {"instanceId": "r1", "definition": {k: RIDDLE[k] for k in ("name", "typeLine", "rules")}}


def test_a_discard_of_two_takes_exactly_the_plans_two_cards() -> None:
    agent, game = _discarding(["Heap", "Pebble"])
    pairs = [("h1", "m1"), ("h1", "p1"), ("p1", "m1")]
    names = {"h1": "Heap", "p1": "Pebble", "m1": "Mire"}
    options = [{"id": f"choose:{k}", "kind": "chooseResolution", "label": f"Choose {names[a]}, {names[b]}",
                "decisions": {"discardCards": [{"instanceId": a}, {"instanceId": b}]}} for k, (a, b) in enumerate(pairs)]
    ask = _decision("resolutionChoice", options, game, "resolution:r1:discardCards", sourceCard=SOURCE)
    response = asyncio.run(agent.make_decision(ask))
    assert response.action_id == "choose:1" and agent.counters["planned.discard"] == 1
    # a card selection: the same two cards
    agent, game = _discarding(["Heap", "Pebble"])
    selection = {"kind": "cardSelection", "candidateCardInstanceIds": ["h1", "p1", "m1"], "minimum": 2, "maximum": 2}
    ask = _decision("resolutionChoice", [{"id": "select", "kind": "chooseCards"}], game,
                    "resolution:r1:discardCards", sourceCard=SOURCE, choice=selection)
    response = asyncio.run(agent.make_decision(ask))
    assert set(response.card_instance_ids or []) == {"h1", "p1"}


def test_the_unless_offer_is_paid_only_when_the_plan_discards_instead() -> None:
    options = [{"id": "pay", "kind": "chooseResolution", "label": "Discard a land",
                "decisions": {"discardCard": [{"instanceId": "m1"}]}},
               {"id": "decline", "kind": "declinePayment", "label": "Decline"}]
    agent, game = _discarding(["Heap", "Pebble"])
    ask = _decision("resolutionChoice", options, game, "resolution:r1:tryPayCost", sourceCard=SOURCE)
    assert asyncio.run(agent.make_decision(ask)).action_id == "decline"
    agent, game = _discarding([], instead="Mire")
    assert asyncio.run(agent.make_decision(ask)).action_id == "pay"
    assert agent.counters["planned.payInstead"] == 1


def test_no_move_of_mine_comes_between_two_discards() -> None:
    net = build_petri_net([RIDDLE] * 4 + [HEAP] * 4 + [PEBBLE] * 4 + [MIRE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Heap": 2, "hand:me:Mire": 1, "mana:me": 3, "mana:me:U": 3,
                    "landPlays:me": 1, REQUEST: 1})
    moves = [t.id for t in net.enabled_transitions(marking) if t.side == "me" and t.kind in PRIORITY_MOVES]
    assert moves == []  # the second discard first
    assert {t.kind for t in net.enabled_transitions(marking) if t.side == "me"} == {"discard"}
    marking[REQUEST] = 0
    after = {t.kind for t in net.enabled_transitions(marking) if t.side == "me" and t.kind in PRIORITY_MOVES}
    assert "cast" in after  # once the discards are made, the moves are back


# -- a spell kept on the stack ----------------------------------------------------------------------


def test_a_move_above_my_kept_spell_is_played_not_passed() -> None:
    zip_ = _card("Zip")
    net = build_petri_net([zip_, MIRE])
    cast = Transition("cast:me:Zip~test", "cast", "me", "Zip", "Zip", inputs=[("hand:me:Zip", const(1))],
                      outputs=[("cast:me", const(1))], provenance={"card": "Zip"})
    _with(net, cast)
    andor = AndOrSearch(net, "me")
    agent = AdversarialPlannerAgent(Stub())
    agent.use_deck([{**zip_, "quantity": 4}, {**MIRE, "quantity": 4}])
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"},
               {"id": "cast-z1", "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zip",
                "decisions": {"castSourceZone": "hand"}}]
    spell = {"instanceId": "k1", "controller": ME, "abilityKind": None, "name": "Kept"}
    game = _game(hand=[_instance("z1", zip_)], stack=[spell])

    def follow(kept: float) -> Node:
        later = Node({"kept:me": 0.0}, mine=True, pn=0.0, evaluated=True, children=None)
        node = Node({"kept:me": kept}, mine=True, pn=0.0, evaluated=True, children=[((Step(cast.id),), later)])
        agent._line = {"net": net, "andor": andor, "root": node, "node": node, "baseline": ({}, {}), "verified": True}
        agent._searcher = lambda decision: (net, andor)  # type: ignore[method-assign]
        agent._marking = lambda net_, decision: dict(node.marking)  # type: ignore[method-assign]
        agent._prepare = lambda *args: None  # type: ignore[method-assign]
        agent._follow = lambda andor_, line, decision, marking: (node, [])  # type: ignore[method-assign]
        return node

    node = follow(1.0)
    decision = _decision("priority", options, game)
    assert agent._held_line(decision, game["stack"]) and agent._held_node is node
    agent._held_node = None
    response = asyncio.run(agent.make_decision(_decision("priority", options, game)))
    assert response.action_id == "cast-z1" and agent.counters["line.heldStack"] == 1
    # the verified proof stays verified while the line goes on above the stack
    assert (agent.last_decision_explanation or {})["proofVerified"] is True
    # no spell kept: the stack resolves first
    follow(0.0)
    assert not agent._held_line(decision, game["stack"])
    assert asyncio.run(agent.make_decision(_decision("priority", options, game))).action_id == "pass"


# -- proliferate ------------------------------------------------------------------------------------


def test_proliferate_takes_the_poisoned_opponent_and_leaves_my_weakened_creature() -> None:
    bear = _card("Bear", "Creature — Bear")
    mine = [_instance("c1", bear, counters={"-1/-1": 1}), _instance("c2", bear, counters={"+1/+1": 1}),
            _instance("c3", bear)]
    theirs = [_instance("t1", bear, THEM, counters={"-1/-1": 1}), _instance("t2", bear, THEM, counters={"+1/+1": 2})]
    game = _game(battlefield=mine, theirs=theirs, their_counters={"poison": 3})
    agent = AdversarialPlannerAgent(Stub())
    players = [{"id": "none", "kind": "chooseResolution", "label": "No players", "decisions": {"proliferatePlayers": []}},
               {"id": "them", "kind": "chooseResolution", "label": "Opponent",
                "decisions": {"proliferatePlayers": [{"playerId": THEM}]}},
               {"id": "both", "kind": "chooseResolution", "label": "Both",
                "decisions": {"proliferatePlayers": [{"playerId": ME}, {"playerId": THEM}]}}]
    ask = _decision("resolutionChoice", players, game, "resolution:x:proliferatePlayers")
    assert asyncio.run(agent.make_decision(ask)).action_id == "them"
    selection = {"kind": "cardSelection", "candidateCardInstanceIds": ["c1", "c2", "t1", "t2"], "minimum": 0,
                 "maximum": 4}
    ask = _decision("resolutionChoice", [{"id": "select", "kind": "chooseCards"}], game,
                    "resolution:x:proliferatePermanents", choice=selection)
    assert set(asyncio.run(agent.make_decision(ask)).card_instance_ids or []) == {"c2", "t1"}
    permanents = [{"id": f"p{k}", "kind": "chooseResolution", "label": "Choose",
                   "decisions": {"proliferatePermanents": [{"instanceId": i} for i in ids]}}
                  for k, ids in enumerate((["c1", "c2", "t1"], ["c2", "t1"], ["c2"]))]
    ask = _decision("resolutionChoice", permanents, game, "resolution:x:proliferatePermanents")
    assert asyncio.run(agent.make_decision(ask)).action_id == "p1"


def test_the_cards_put_back_on_the_library_are_the_plans_in_its_order() -> None:
    hand = {"kind": "hand", "player": {"kind": "controllerOf", "object": SELF}}
    ponder = _card("Swell", rules=[{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "chooseCards", "id": "back", "count": {"kind": "integer", "value": 2},
         "player": hand["player"], "from": {"kind": "cardsInZone", "where": None, "zone": hand}},
        {"kind": "chooseOrder", "id": "order", "objects": {"kind": "decisionResult", "decisionId": "back"}},
        {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "order"},
         "to": {"kind": "library", "player": hand["player"], "position": "top"}}]}])
    net = build_petri_net([ponder] * 4 + [HEAP] * 4 + [PEBBLE] * 4 + [MIRE] * 8)
    plan = [Step("cast:me:Swell"), Step("putBack:me:top:Mire"), Step("putBack:me:top:Heap"), Step("pass:me:main1")]
    source = {"instanceId": "r1", "definition": {k: ponder[k] for k in ("name", "typeLine", "rules")}}
    options = [{"id": "select", "kind": "chooseCards"}]

    def ask(agent: Any, kind: str, request: str, **choice: Any) -> Any:
        game = _game(hand=[_instance(i, c) for i, c in (("h1", HEAP), ("p1", PEBBLE), ("m1", MIRE))])
        decision = _decision("resolutionChoice", options, game, f"resolution:r1:{request}", sourceCard=source,
                             choice={"kind": kind, "decisionId": request, **choice})
        return asyncio.run(agent.make_decision(decision)).card_instance_ids

    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0]
    picked = ask(agent, "cardSelection", "back", candidateCardInstanceIds=["h1", "p1", "m1"], minimum=2, maximum=2)
    assert set(picked) == {"h1", "m1"}
    # the last one put back is the top one, the first of the order given
    assert ask(agent, "cardOrder", "order", cardInstanceIds=["m1", "h1"]) == ["h1", "m1"]
    assert agent.counters["planned.putBack"] == 2 and agent._put_backs == []
