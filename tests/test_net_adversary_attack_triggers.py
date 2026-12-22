"""The follower answers what the attack triggers of the plan ask once the attackers are declared:
the card one returns, the creature a returned Aura enchants, a "you may" declined."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import Transition, build_petri_net, const
from deepdeck_examples.effect_graph.search import SearchResult, Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"


def _creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Elf", "manaCost": "{1}{G}", "power": "3", "toughness": "3",
            "rules": []}


CHIEF, SCOUT, OAF = _creature("Chief"), _creature("Scout"), _creature("Oaf")
WINGS = {"name": "Wings", "typeLine": "Enchantment — Aura", "manaCost": "{1}{U}", "rules": []}


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def _card(instance: str, definition: dict[str, Any], zone: str) -> dict[str, Any]:
    return {"instanceId": instance, "definition": definition, "owner": ME, "controller": ME, "zone": zone}


def _asks(request: str, source: dict[str, Any], options: list[dict[str, Any]],
          choice: dict[str, Any] | None = None) -> Decision:
    game = {"turnNumber": 3, "step": "declareAttackers", "activePlayer": 0, "stack": [], "players": [
        {"id": ME, "life": 20, "library": [], "hand": [],
         "battlefield": [_card("c1", CHIEF, "battlefield"), _card("o1", OAF, "battlefield"),
                         _card("s1", SCOUT, "battlefield")],
         "graveyard": [_card("o2", OAF, "graveyard"), _card("s2", SCOUT, "graveyard"), _card("w2", WINGS, "graveyard")]},
        {"id": THEM, "life": 20, "library": [], "hand": [], "battlefield": [], "graveyard": []}]}
    return Decision(request, ME, {"id": request, "kind": "resolutionChoice", "options": options, "playerId": ME,
                               "sourceCard": source, "choice": choice or {}}, Game(game, ME))


def _picks(slot: str, *ids: str) -> list[dict[str, Any]]:
    return [{"id": f"pick-{i}", "kind": "chooseResolution", "label": "Choose", "decisions": {slot: [{"instanceId": i}]}}
            for i in ids]


def _after_attacks(*triggers: Transition) -> AdversarialPlannerAgent:
    """The agent once it has planned the attack of the Chief and the Oaf and these triggers."""
    net = build_petri_net([CHIEF] * 5 + [SCOUT] * 5 + [OAF] * 5 + [WINGS] * 5, [OAF] * 20)
    for t in triggers:
        net.add(t)
    plan = [Step("attack:me:Chief"), Step(triggers[0].id), Step("attack:me:Oaf"),
            *(Step(t.id) for t in triggers[1:]), Step("pass:me:declareAttackers")]
    agent = AdversarialPlannerAgent(_Stub())
    agent._search = lambda decision: (net, SearchResult("found", plan))  # type: ignore[method-assign]
    declared = asyncio.run(agent._combat_plan(Decision("attackers:3", ME, {"kind": "attackers"}, Game({"players": []}, ME))))
    assert declared["todo"] == [("Chief", None), ("Oaf", None)]
    return agent


def test_the_card_an_attack_trigger_returns_and_what_its_aura_enchants() -> None:
    agent = _after_attacks(
        Transition("trigger:me:Chief:0:Scout", "trigger", "me", "Chief", inputs=[("gy:me:Scout", const(1))],
                   provenance={"card": "Chief", "picks": "Scout"}),
        Transition("trigger:me:Scout:enter0:Wings^Oaf@atk", "trigger", "me", "Scout",
                   inputs=[("gy:me:Wings", const(1)), ("atk:me:Oaf", const(1))],
                   provenance={"card": "Scout", "picks": "Wings", "returns": "Wings", "enchants": "Oaf"}))
    first = agent._planned_trigger_target(_asks("t1", _card("c1", CHIEF, "battlefield"), _picks("t", "o2", "s2")))
    assert first is not None and first.action_id == "pick-s2"
    second = agent._planned_trigger_target(_asks("t2", _card("s1", SCOUT, "battlefield"), _picks("t", "o2", "w2")))
    assert second is not None and second.action_id == "pick-w2"
    third = agent._planned_trigger_target(_asks("t3", _card("s1", SCOUT, "battlefield"), _picks("aura", "s1", "o1")))
    assert third is not None and third.action_id == "pick-o1"


def test_an_optional_trigger_the_plan_declines_is_declined() -> None:
    agent = _after_attacks(
        Transition("trigger:me:Chief:0:Scout", "trigger", "me", "Chief", provenance={"card": "Chief", "picks": "Scout"}),
        Transition("trigger:me:Chief:0:declined", "trigger", "me", "Chief", provenance={"card": "Chief", "declined": True}))
    labels = ["Decline", "Perform the optional effects"]
    options = [{"id": f"choose-{k}", "kind": "chooseResolution", "label": f"Choose {label}", "decisions": {"o": [label]}}
               for k, label in enumerate(labels)]
    answers = [agent._planned_payment(_asks("resolution:s:o", _card("c1", CHIEF, "battlefield"), options,
                                            {"kind": "optionSelection", "options": labels})) for _ in range(2)]
    assert [a.action_id if a else None for a in answers] == ["choose-1", "choose-0"]
