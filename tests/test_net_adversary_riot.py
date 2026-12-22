"""The follower answers a riot choice, printed or granted, as the plan's move takes it, and pays a
"sacrifice two other creatures" cost with the two the plan names."""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import Transition, build_petri_net, const
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_planner import _permanent_state

ME, THEM = "seat-1", "seat-2"
SEER = {"name": "Seer", "typeLine": "Creature — Human", "manaCost": "{B}", "power": "1", "toughness": "2", "rules": []}
GOAT = {**SEER, "name": "Goat"}
IMP = {**SEER, "name": "Imp"}


class Stub(Agent):
    def __init__(self) -> None:
        self.last_decision_explanation: dict[str, object] | None = None


def _decision(kind: str, options: list[dict[str, Any]], battlefield: list[dict[str, Any]], **extra: Any) -> Decision:
    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [],
            "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": battlefield, "graveyard": []},
                        {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [], "graveyard": []}]}
    return Decision("d", ME, {"id": "d", "kind": kind, "options": options, "playerId": ME, **extra}, Game(game, ME))


def _card(instance: str, definition: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"instanceId": instance, "controller": ME, "owner": ME, "tapped": False, "definition": definition, **extra}


def test_a_riot_choice_is_answered_as_the_plan_takes_it() -> None:
    net = build_petri_net([SEER])
    for suffix, plus, haste in (("~haste", 0, True), ("~hasteplus1", 1, True)):
        net.add(Transition(f"cast:me:Seer{suffix}", "cast", "me", "Seer", "Seer", provenance={
            "card": "Seer", "riot": [{"side": "me", "card": "Seer", "plus": plus, "haste": haste}]}))
    source = _card("s1", SEER)

    def ask(agent: AdversarialPlannerAgent, key: str) -> str | None:
        options = [{"id": f"choose:{value}", "kind": "chooseResolution", "cardInstanceId": "s1", "label": f"Choose {value}",
                    "decisions": {key: value}} for value in ("+1/+1 counter", "haste")]
        response = agent._planned_riot(_decision("replacementChoice", options, [], sourceCard=source))
        return None if response is None else response.action_id

    agent = AdversarialPlannerAgent(Stub())
    agent._first_action(net, [Step("cast:me:Seer~haste")])
    assert ask(agent, "riotChoice") == "choose:haste"
    assert ask(agent, "riotChoice") is None  # another creature's: not this step's
    agent._first_action(net, [Step("cast:me:Seer~hasteplus1")])
    assert [ask(agent, f"grantedRiotChoice:r{i}:{i}") for i in range(2)] == ["choose:+1/+1 counter", "choose:haste"]


def test_an_activation_sacrifices_the_two_creatures_the_plan_names() -> None:
    net = build_petri_net([SEER, GOAT, IMP])
    net.add(Transition("act:me:Seer:0~Goat~Imp", "activate", "me", "Seer", "Seer", inputs=[("bf:me:Seer", const(1))],
                       provenance={"card": "Seer", "ability": 0, "sacrifices": "Imp", "sacrificed": ["Goat", "Imp"]}))
    board = [_card("s1", SEER), _card("s2", SEER), _card("g1", GOAT), _card("i1", IMP)]
    options = [{"id": f"act-{a}-{b}", "kind": "activateAbility", "cardInstanceId": "s1", "label": "Activate Seer",
                "decisions": {"abilityRuleIndex": 0, "costPermanent": [{"permanent": {"instanceId": a}},
                                                                        {"permanent": {"instanceId": b}}]}}
               for a, b in (("s2", "g1"), ("s2", "i1"), ("g1", "i1"))]
    agent = AdversarialPlannerAgent(Stub())
    matched = agent._matching(_decision("priority", options, board), net, Step("act:me:Seer:0~Goat~Imp"))
    assert [a.id for a in matched] == ["act-g1-i1"]


def test_a_creature_riot_gave_haste_is_ready() -> None:
    hasty = {**SEER, "rules": [{"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "haste"}}]}
    board = [_card("s1", hasty, summoningSick=True), _card("s2", SEER, summoningSick=True)]
    game = _decision("priority", [], board).game
    assert _permanent_state(game, "s1") == "bf" and _permanent_state(game, "s2") == "new"
