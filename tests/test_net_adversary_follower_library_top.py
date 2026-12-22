"""The follower's choices around a known draw: the card a trigger puts on top of my library, and a plain
draw when a card with dredge could replace it."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game
from test_effect_graph_hold_activation import THIEF, _position

from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[-1]


def test_the_follower_draws_when_the_plan_does_not_dredge_and_puts_the_plans_card_on_top() -> None:
    net, _ = _position()
    move = next(t for t in net.transitions.values() if t.kind == "activate" and t.card == "Cleric" and t.side == "me")
    top = next(t for t in net.transitions.values() if t.kind == "trigger" and t.provenance.get("toTop") == "Cleric")
    draw = next(t for t in net.transitions.values() if t.kind == "draw" and t.side == "me" and t.card == "Cleric")
    options = [{"id": "draw", "kind": "chooseResolution", "label": "Draw a card", "decisions": {"dredgeSource": None}},
               {"id": "dredge", "kind": "chooseResolution", "cardInstanceId": "t1", "label": "Dredge Thief (4)",
                "decisions": {"dredgeSource": "t1"}}]
    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": seat, "life": 20, "library": [], "hand": [], "battlefield": [],
         "graveyard": [{"instanceId": "t1", "owner": seat, "definition": THIEF}] if seat == "seat-1" else []}
        for seat in ("seat-1", "seat-2")]}
    ask = Decision("d", "seat-1", {"id": "d", "kind": "replacementChoice", "options": options, "playerId": "seat-1"},
                   Game(game, "seat-1"))
    for after, answer in ((draw.id, "draw"), ("dredge:me:Thief", "dredge")):
        agent = AdversarialPlannerAgent(_Stub())
        agent._first_action(net, [Step(move.id), Step(top.id), Step(after)])
        assert [card for _, card, _, _ in agent._trigger_aims] == ["Cleric"]
        assert asyncio.run(agent.make_decision(ask)).action_id == answer
