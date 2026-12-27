"""The net follower answers the targets a planned move picks by name once it is cast (X cards
returned from a graveyard): the option holding exactly the plan's cards, never the first one."""

from __future__ import annotations

import asyncio
from itertools import combinations
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _pick_names

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
X = {"kind": "decisionResult", "decisionId": "xValue"}


def creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": "1", "toughness": "1",
            "rules": []}


RECALL = {"name": "Recall", "typeLine": "Sorcery", "manaCost": "{X}{W}{W}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [{
        "kind": "chooseTargets", "id": "targetCardOperand", "minimum": X, "maximum": X,
        "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Creature"},
                       "zone": {"kind": "graveyard", "player": CONTROLLER}}}]},
    "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "targetCardOperand"},
                 "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}}]}]}
FOX, ELK, OWL = creature("Fox"), creature("Elk"), creature("Owl")
GRAVEYARD = {"g-fox": FOX, "g-elk": ELK, "g-owl1": OWL, "g-owl2": OWL}


class Stub(Agent):
    """Playbook v2's place: the first legal option."""

    def __init__(self) -> None:
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def game(graveyard: dict[str, dict[str, Any]]) -> Game:
    def card(i: str, definition: dict[str, Any]) -> dict[str, Any]:
        return {"instanceId": i, "controller": ME, "owner": ME, "definition": definition}

    return Game({"turnNumber": 1, "step": "precombatMain", "activePlayer": 0,
                 "players": [{"id": ME, "life": 1, "library": [], "hand": [card("r1", RECALL)], "battlefield": [],
                              "graveyard": [card(i, d) for i, d in graveyard.items()], "landPlaysRemaining": 0},
                             {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 0, "battlefield": [],
                              "graveyard": []}]}, ME)


def cast_decision(graveyard: dict[str, dict[str, Any]], x: int) -> Decision:
    options = [{"id": f"cast:r1:{n}", "kind": "castSpell", "cardInstanceId": "r1", "label": f"Cast Recall (X = {n})",
                "decisions": {"xValue": n}} for n in range(1, x + 1)]
    return Decision("p", ME, {"id": "p", "kind": "priority", "options": options, "playerId": ME}, game(graveyard))


def targets_decision(graveyard: dict[str, dict[str, Any]], x: int) -> Decision:
    """The Engine's shape: one option per combination of X candidates, the first one without the plan's."""
    ids = list(graveyard)
    request = "castingTargets:seat-1:recall:r1:targetCardOperand"
    options = [{"id": f"{request}:{k}", "kind": "chooseResolution", "cardInstanceId": "r1",
                "label": "Target " + ", ".join(chosen), "decisions": {"targetCardOperand": list(chosen)}}
               for k, chosen in enumerate(combinations(ids, x))]
    raw = {"id": request, "kind": "resolutionChoice", "playerId": ME, "options": options,
           "choice": {"kind": "cardSelection", "decisionId": "targetCardOperand", "candidateCardInstanceIds": ids,
                      "minimum": x, "maximum": x, "prompt": f"Choose {x}..={x} target(s) for Recall"},
           "sourceCard": {"instanceId": "r1", "definition": RECALL}, "sourceCardInstanceId": "r1"}
    return Decision(request, ME, raw, game(graveyard))


def follow(step: str, graveyard: dict[str, dict[str, Any]], x: int) -> tuple[AdversarialPlannerAgent, Any]:
    net = build_petri_net([RECALL, FOX, ELK, OWL, OWL], [creature("Bear")])
    assert step in net.transitions
    agent = AdversarialPlannerAgent(Stub())
    matched = agent._matching(cast_decision(graveyard, x), net, Step(step))
    assert [a.id for a in matched] == [f"cast:r1:{x}"]  # the X the plan pays
    return agent, asyncio.run(agent.make_decision(targets_decision(graveyard, x)))


def test_the_names_a_step_picks_are_a_multiset() -> None:
    assert _pick_names("Elk+2xOwl") == {"elk": 1, "owl": 2}
    assert _pick_names("Xenops") == {"xenops": 1}


def test_the_targets_of_an_x_spell_are_the_cards_the_plan_returns() -> None:
    agent, response = follow("cast:me:Recall:x3:Elk+2xOwl", GRAVEYARD, 3)
    assert sorted(response.card_instance_ids) == ["g-elk", "g-owl1", "g-owl2"]  # not the Fox of the first option
    assert agent.counters["planned.picks"] == 1
    assert "Elk+2xOwl" in str(agent.last_decision_explanation["reason"])


def test_copies_of_a_picked_card_are_interchangeable() -> None:
    _, response = follow("cast:me:Recall:x2:Elk+Owl", GRAVEYARD, 2)
    picked = sorted(response.card_instance_ids)
    assert picked[0] == "g-elk" and picked[1] in {"g-owl1", "g-owl2"}


def test_a_single_picked_card_is_targeted_too() -> None:
    _, response = follow("cast:me:Recall:x1:Owl", GRAVEYARD, 1)
    assert response.card_instance_ids in (["g-owl1"], ["g-owl2"])


def test_cards_no_option_holds_are_logged_and_playbook_v2_chooses() -> None:
    graveyard = {"g-fox": FOX, "g-elk": ELK, "g-owl1": OWL}  # one Owl short of the plan
    agent, response = follow("cast:me:Recall:x3:Elk+2xOwl", graveyard, 3)
    assert agent.counters["planned.picksUnmapped"] == 1
    assert "Elk+2xOwl" in str((agent.last_decision_explanation or {})["netPlan"]["unmapped"])
    assert response is not None


def test_a_wish_is_accepted_then_takes_the_planned_card_of_the_sideboard() -> None:
    def way(label: str, zone: str) -> dict[str, Any]:
        return {"label": label, "effects": [{"kind": "chooseCards", "id": "taken", "player": CONTROLLER, "candidates": {
            "kind": "cards", "where": None, "zone": {"kind": zone, "player": CONTROLLER}}}]}

    wish = {"name": "Wish", "typeLine": "Sorcery", "manaCost": "{W}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [{"kind": "optionalEffects", "player": CONTROLLER, "effects": [
            {"kind": "chooseOneEffect", "player": CONTROLLER, "options": [way("in exile", "exile"), way("outside", "outsideGame")]},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "taken"},
             "to": {"kind": "hand", "player": CONTROLLER}}]}]}]}
    side = [{**FOX, "isSideboard": True}, {**ELK, "isSideboard": True}]
    net = build_petri_net([wish, *side], [creature("Bear")])
    def held(i: str, definition: dict[str, Any]) -> dict[str, Any]:
        return {"instanceId": i, "controller": ME, "owner": ME, "definition": definition}

    table = Game({"turnNumber": 1, "step": "precombatMain", "activePlayer": 0, "players": [
        {"id": ME, "life": 1, "library": [], "hand": [held("w1", wish)], "battlefield": [], "graveyard": [],
         "sideboard": [held(f"s-{d['name']}", d) for d in side]},
        {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 0, "battlefield": [], "graveyard": []}]}, ME)

    def ask(options: list[dict[str, Any]], kind: str = "resolutionChoice", choice: dict[str, Any] | None = None) -> Decision:
        raw = {"id": "ask", "kind": kind, "playerId": ME, "options": options, "choice": choice or {},
               "sourceCard": {"instanceId": "w1", "definition": wish}, "sourceCardInstanceId": "w1"}
        return Decision("ask", ME, raw, table)

    def named(*labels: str) -> Decision:  # the Engine's shape: the answer's words are its decision
        return ask([{"id": label, "kind": "chooseResolution", "cardInstanceId": "w1", "label": f"Choose {label}",
                     "decisions": {"chooseOption:stack:1": [label]}} for label in labels])

    agent = AdversarialPlannerAgent(Stub())
    agent._matching(ask([{"id": "cast", "kind": "castSpell", "cardInstanceId": "w1", "label": "Cast Wish"}], "priority"),
                    net, Step("cast:me:Wish:Elk"))
    answer = lambda decision: asyncio.run(agent.make_decision(decision))  # noqa: E731
    assert answer(named("Decline", "Perform the optional effects")).action_id == "Perform the optional effects"
    assert answer(named("in exile", "outside")).action_id == "outside"
    picked = answer(ask([{"id": "resolve", "kind": "resolveChoice", "cardInstanceId": "w1"}], choice={
        "kind": "cardSelection", "decisionId": "taken", "candidateCardInstanceIds": ["s-Fox", "s-Elk"], "minimum": 1, "maximum": 1}))
    assert picked.card_instance_ids == ["s-Elk"]
