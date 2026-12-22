"""The follower's answers about the cards I look at on top of my library: the plan's next draws come
first, in the order it draws them, a scry keeps them on top, no optional shuffle sends them away; and
a trigger takes from my library the card the plan takes. What the plan does not say is Playbook v2's."""

from __future__ import annotations

import asyncio
from itertools import permutations
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game
from test_effect_graph_own_draws import (
    DECK,
    LIBRARY,
    LOOKED,
    ME,
    PEBBLE,
    SELF,
    _draw,
    _look,
    _n,
    _position,
    _put_back,
    _spell,
)

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _flat_plan

SEAT, THEM = "seat-1", "seat-2"
KEPT = {"kind": "decisionResult", "decisionId": "kept"}
MUSE = _spell("Muse", _look(3), *_put_back(LOOKED, "top"),  # three in any order, you may shuffle, draw
              {"kind": "optionalEffects", "player": ME, "effects": [{"kind": "shuffleZone", "zone": LIBRARY}]}, _draw(1))
SCOUT = {"name": "Scout", "typeLine": "Creature — Test", "manaCost": "{1}", "power": "1", "toughness": "1", "rules": [{
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF}, "effects": [
        _look(2), {"kind": "chooseCards", "id": "kept", "from": LOOKED, "count": _n(1), "player": ME},
        {"kind": "moveCards", "cards": KEPT, "to": {"kind": "hand", "player": ME}},
        {"kind": "moveCards", "cards": {"kind": "setDifference", "left": LOOKED, "right": KEPT},
         "to": {**LIBRARY, "position": "bottom"}}]}]}
CARDS = [*DECK, MUSE, SCOUT]
NAMED = {c["name"]: c for c in CARDS}
NET = build_petri_net(CARDS, [PEBBLE])


class _Stub(Agent):
    """Playbook v2's place: the cards in the order asked backwards, all of a selection, the last option."""

    last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[-1]

    async def choose_resolution(self, decision: Decision) -> Any:
        choice = decision.choice or {}
        ids = choice.get("cardInstanceIds") or choice.get("candidateCardInstanceIds")
        return decision.choose_cards(*ids[::-1][:choice.get("maximum")]) if ids else decision.actions[-1]


def _following(*steps: str) -> AdversarialPlannerAgent:
    agent = AdversarialPlannerAgent(_Stub())
    agent._first_action(NET, [Step(s) for s in steps])
    return agent


def _ask(agent: AdversarialPlannerAgent, source: str, choice: dict[str, Any], options: list[Any],
         library: list[str], stack: int = 1) -> Any:
    """The Engine's request as `source` resolves; `library`: top first, each card's id its name and rank."""
    def card(name: str, i: str) -> dict[str, Any]:
        return {"instanceId": i, "owner": SEAT, "controller": SEAT, "definition": NAMED[name]}

    cards = [card(name, f"{name}{k}") for k, name in enumerate(library)]
    game = {"turnNumber": 1, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": seat, "life": 20, "library": cards[::-1] if seat == SEAT else [], "hand": [], "battlefield": [],
         "graveyard": []} for seat in (SEAT, THEM)]}
    request = f"resolution:stack:{stack}:{choice['decisionId']}"
    raw = {"id": request, "kind": "resolutionChoice", "playerId": SEAT, "choice": choice,
           "sourceCard": card(source, "source"), "sourceCardInstanceId": "source",
           "options": [{"id": f"o{k}", "kind": "chooseResolution", "cardInstanceId": "source",
                        "label": f"Choose {value[0] if value else 'none'}", "decisions": {choice["decisionId"]: value}}
                       for k, value in enumerate(options)]}
    return asyncio.run(agent.make_decision(Decision(request, SEAT, raw, Game(game, SEAT))))


def _order(agent: AdversarialPlannerAgent, source: str, library: list[str], stack: int = 1) -> list[str]:
    ids = [f"{name}{k}" for k, name in enumerate(library)]
    response = _ask(agent, source, {"kind": "cardOrder", "decisionId": "order", "cardInstanceIds": ids},
                    [list(p) for p in permutations(ids)], library, stack)
    return list(response.card_instance_ids)


def _shuffle(agent: AdversarialPlannerAgent) -> str:
    keep, shuffle = "Keep the current order", "Shuffle the library"
    return str(_ask(agent, "Muse", {"kind": "optionSelection", "decisionId": "chooseOption:stack:1:2",
                                    "options": [keep, shuffle]}, [[keep], [shuffle]], ["Pebble"]).action_id)


def test_the_cards_the_plan_draws_go_on_top_in_the_order_it_draws_them() -> None:
    library = ["Pebble", "Spark", "Grind"]
    agent = _following("cast:me:Muse", "draw:me:Spark@ordered", "cast:me:Study", "draw:me:Pebble@ordered")
    assert _order(agent, "Muse", library) == ["Spark1", "Pebble0", "Grind2"]
    assert agent.counters["planned.libraryOrder"] == 1
    assert _shuffle(agent) == "o0"  # the same look: its order is kept
    one = _following("cast:me:Muse", "draw:me:Spark@ordered")
    assert _order(one, "Muse", library) == ["Spark1", "Grind2", "Pebble0"]  # the rest is Playbook v2's


@pytest.mark.parametrize("card", ["Sort", "Peer"])
def test_the_line_of_a_proof_says_the_order(card: str) -> None:
    net, marking = _position(card, ["Pebble", "Spark"])  # only a Spark drawn first wins
    search = AndOrSearch(net, "me")
    root = search.prove(marking, max_nodes=3000, max_seconds=20).root
    assert root is not None
    agent = AdversarialPlannerAgent(_Stub())
    agent._first_action(net, _flat_plan(search, search.proof_line(root)[0]))
    assert _order(agent, card, ["Spark", "Pebble"]) == ["Spark0", "Pebble1"]
    assert agent.counters["planned.libraryOrder"] == 1


def test_a_plan_that_draws_none_of_them_leaves_the_order_and_the_shuffle_to_playbook_v2() -> None:
    agent = _following("cast:me:Muse", "cast:me:Spark")
    assert _order(agent, "Muse", ["Pebble", "Spark", "Grind"]) == ["Grind2", "Spark1", "Pebble0"]
    assert _shuffle(agent) == "o1" and not agent.counters["planned.keepOrder"]


@pytest.mark.parametrize(("draw", "bottom"), [("draw:me:Spark@ordered", []), (None, ["Spark1", "Pebble0"])])
def test_a_scry_keeps_on_top_the_cards_the_plan_draws(draw: str | None, bottom: list[str]) -> None:
    library = ["Pebble", "Spark"]
    agent = _following("cast:me:Peer", *([draw] if draw else ["cast:me:Spark"]))
    choice = {"kind": "cardSelection", "decisionId": "down", "minimum": 0, "maximum": 2,
              "candidateCardInstanceIds": ["Pebble0", "Spark1"]}
    response = _ask(agent, "Peer", choice, [[], ["Pebble0"], ["Spark1"], ["Pebble0", "Spark1"]], library)
    assert response.card_instance_ids == bottom
    if draw:
        assert _order(agent, "Peer", library) == ["Spark1", "Pebble0"]


def test_each_look_has_the_draws_made_in_its_own_order() -> None:
    agent = _following("cast:me:Sort", "draw:me:Spark@ordered", "cast:me:Sort", "draw:me:Pebble@ordered")
    assert _order(agent, "Sort", ["Pebble", "Spark"], stack=1) == ["Spark1", "Pebble0"]
    assert _order(agent, "Sort", ["Spark", "Pebble"], stack=2) == ["Pebble1", "Spark0"]
    # a look the plan has behind it (still on the Engine's stack), then a mill that forgets the order
    late = _following("cast:me:Study", "draw:me:Spark@ordered", "cast:me:Grind@ordered", "draw:me:Pebble@ordered")
    assert late._looks[0][1] == ["Spark"]
    assert _order(late, "Sort", ["Pebble", "Spark"]) == ["Spark1", "Pebble0"]


def test_a_look_at_cards_ordered_before_goes_on_with_the_same_draws() -> None:
    agent = _following("cast:me:Muse", "draw:me:Spark@ordered", "cast:me:Sort@ordered", "draw:me:Pebble@ordered")
    assert [draws for _, draws in agent._looks] == [[], ["Spark", "Pebble"], ["Pebble"]]


def test_a_decision_the_plan_does_not_play_forgets_its_looks() -> None:
    agent = _following("cast:me:Sort", "draw:me:Spark@ordered")
    priority = Decision("p", SEAT, {"id": "p", "kind": "priority", "playerId": SEAT, "options": [
        {"id": "pass", "kind": "passPriority", "label": "Pass"}]}, Game({"players": [], "stack": []}, SEAT))
    asyncio.run(agent._fall_back(priority, "unmapped"))
    assert _order(agent, "Sort", ["Spark", "Pebble"]) == ["Pebble1", "Spark0"]


def test_a_trigger_takes_among_the_top_cards_the_one_the_plan_takes() -> None:
    take = next(t for t in NET.transitions.values() if t.kind == "trigger" and t.card == "Scout"
                and t.provenance.get("picks") == "Spark")
    cast = next(t for t in NET.transitions.values() if t.kind == "cast" and t.side == "me" and t.card == "Scout")
    agent = _following(cast.id, take.id)
    choice = {"kind": "cardSelection", "decisionId": "kept", "minimum": 1, "maximum": 1,
              "candidateCardInstanceIds": ["Spark0", "Pebble1"]}
    response = _ask(agent, "Scout", choice, [["Pebble1"], ["Spark0"]], ["Spark", "Pebble"])
    assert response.card_instance_ids == ["Spark0"] and agent.counters["planned.triggerTarget"] == 1
