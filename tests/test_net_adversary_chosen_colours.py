"""The colour a planned move chooses as it resolves ("protection from the colour of your choice"):
the net's variant records it, and the follower answers the Engine's request with it, whatever paid
for the move and however many of them wait on the stack."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
COLOR = "resolutionColor"
WORDS = ("white", "blue", "black", "red", "green")
TARGET = [{"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
           "candidates": {"kind": "permanents", "controller": YOU,
                          "where": {"kind": "cardTypeContains", "value": "Creature"}}}]


def _shield(target: dict[str, Any], *fixed: str) -> list[dict[str, Any]]:
    """Protection from the colour of my choice (and from the `fixed` ones) until end of turn."""
    return [{"kind": "chooseColor", "id": COLOR, "player": YOU},
            {"kind": "grantAbility", "duration": {"kind": "untilEndOfCurrentTurn"}, "object": target,
             "ability": {"kind": "keywordAbility", "source": SELF, "ability": {
                 "kind": "protection", "from": [*fixed, {"kind": "chosenColor", "decisionId": COLOR}]}}}]


def _rule(kind: str, effects: list[dict[str, Any]], decisions: Any = (), **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "source": SELF, "effects": effects,
            "declaration": {"kind": "castingDeclaration", "decisions": list(decisions)}, **extra}


CHOSEN = {"kind": "chosenTarget", "id": "target"}
SQUIRE = {"name": "Prism Squire", "typeLine": "Creature — Test", "manaCost": "{1}{W}", "power": "2", "toughness": "2",
          "rules": [_rule("activatedAbility", _shield(SELF), costs=[{"kind": "payMana", "manaCost": "{W}"}])]}
GIFT = {"name": "Prism Gift", "typeLine": "Instant", "manaCost": "{W}",
        "rules": [_rule("spellAbility", _shield(CHOSEN, "red"), TARGET)]}
SHRINE = {"name": "Prism Shrine", "typeLine": "Land", "manaCost": "",
          "rules": [_rule("triggeredAbility", _shield(CHOSEN), TARGET,
                          event={"kind": "enterBattlefield", "object": SELF})]}
MEADOW = {"name": "Meadow", "typeLine": "Basic Land — Plains", "manaCost": "", "rules": []}
NET = build_petri_net([SQUIRE, GIFT, SHRINE, MEADOW], [])
RED = "act:me:Prism Squire:0+protection:R@Prism Squire"
THEN_GREEN = "act:me:Prism Squire:0+protection:G@Prism Squire+protection:R"
PASS = "pass:me:main1"


class First(Agent):
    """Playbook v2's place: the first option of any request."""

    async def make_decision(self, decision: Decision) -> Any:
        return decision.choose(decision.actions[0])


def _ask(agent: AdversarialPlannerAgent, card: dict[str, Any]) -> str:
    """The colour the agent answers to the request `card` makes as it resolves."""
    source = {"instanceId": "c1", "definition": card}
    options = [{"id": word, "kind": "chooseResolution", "cardInstanceId": "c1", "label": f"Choose {word}",
                "decisions": {COLOR: [word]}} for word in WORDS]
    raw = {"id": "r", "kind": "resolutionChoice", "playerId": ME, "options": options, "sourceCard": source,
           "choice": {"decisionId": COLOR, "kind": "optionSelection", "options": list(WORDS)}}
    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": ME, "life": 20, "library": [], "hand": [], "battlefield": [], "graveyard": []},
        {"id": THEM, "life": 20, "libraryCount": 9, "handCount": 0, "battlefield": [], "graveyard": []}]}
    return str(asyncio.run(agent.make_decision(Decision("r", ME, raw, Game(game, ME)))).action_id)


def _play(agent: AdversarialPlannerAgent, *plan: str) -> None:
    steps = [Step(t) for t in (*plan, PASS)]
    assert all(s.transition in NET.transitions for s in steps)
    assert agent._first_action(NET, steps) is steps[0]


def test_each_variant_records_the_colour_it_chose_and_the_card_that_asks() -> None:
    chosen = {t.id: t.provenance["chosenColours"] for t in NET.transitions.values() if "chosenColours" in t.provenance}
    assert chosen[RED] == [("Prism Squire", "R")] and chosen[THEN_GREEN] == [("Prism Squire", "G")]
    # "from red and from the colour of your choice": the colour chosen, not the fixed one
    assert chosen["cast:me:Prism Gift+protection:WR@Prism Squire"] == [("Prism Gift", "W")]
    assert chosen["cast:me:Prism Gift+protection:R@Prism Squire"] == [("Prism Gift", "R")]
    assert chosen["play:me:Prism Shrine+protection:B@Prism Squire"] == [("Prism Shrine", "B")]


def test_an_ability_a_spell_and_a_trigger_get_the_colour_the_plan_chose() -> None:
    for move, card, word in ((RED, SQUIRE, "red"), ("cast:me:Prism Gift+protection:WR@Prism Squire", GIFT, "white"),
                             ("play:me:Prism Shrine+protection:B@Prism Squire", SHRINE, "black")):
        agent = AdversarialPlannerAgent(First())
        _play(agent, move)
        assert _ask(agent, card) == word, move
        assert agent.counters["planned.chosenColour"] == 1


def test_the_colour_is_kept_when_separate_taps_paid_for_the_move() -> None:
    agent = AdversarialPlannerAgent(First())
    tap = next(t.id for t in NET.transitions.values() if t.kind == "mana" and t.card == "Meadow")
    agent._paying = {"steps": [Step(RED)]}
    _play(agent, tap, RED)  # the tap first: no move made yet
    assert not agent._chosen_colours
    agent._paying = None
    _play(agent, RED)
    assert _ask(agent, SQUIRE) == "red"


def test_two_activations_get_their_own_colours_in_turn_or_both_on_the_stack() -> None:
    agent = AdversarialPlannerAgent(First())
    _play(agent, RED)
    assert _ask(agent, SQUIRE) == "red"
    _play(agent, THEN_GREEN)
    assert _ask(agent, SQUIRE) == "green"
    _play(agent, RED)
    _play(agent, THEN_GREEN)  # above the first: it resolves first
    assert [_ask(agent, SQUIRE), _ask(agent, SQUIRE)] == ["green", "red"]


def test_a_move_the_engine_does_not_offer_leaves_no_colour_to_answer() -> None:
    agent = AdversarialPlannerAgent(First())
    _play(agent, RED)
    _play(agent, THEN_GREEN)
    agent._unmapped(THEN_GREEN)
    assert _ask(agent, SQUIRE) == "red"
