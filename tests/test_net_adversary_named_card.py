"""The follower names the card its plan names, then takes the cards with that name its search
finds, from the zones the plan takes them from. Invented cards."""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
AIMED = {"kind": "chosenTarget", "id": "targetPlayer"}
NAMED = {"kind": "chosenCardName", "decisionId": "cardName"}
ERASE: dict[str, Any] = {"name": "Test Name Hunt", "typeLine": "Sorcery", "manaCost": "{1}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {
            "kind": "players", "where": {"kind": "isOpponentOf", "player": YOU}}}]},
    "effects": [
        {"kind": "chooseCardName", "id": "cardName", "player": YOU},
        {"kind": "chooseCards", "id": "searched", "minimum": 0, "maximum": 4, "player": YOU,
         "from": {"kind": "union", "sets": [{"kind": "cardsInZone", "where": NAMED, "zone": {"kind": zone, "player": AIMED}}
                                            for zone in ("graveyard", "hand", "library")]}},
        {"kind": "moveCards", "bind": "exiled", "cards": {"kind": "decisionResult", "decisionId": "searched"},
         "to": {"kind": "exile", "player": AIMED}}]}]}
OX = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}
ELK = {**OX, "name": "Elk", "typeLine": "Creature — Elk"}


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def _card(instance: str, definition: dict[str, Any], owner: str) -> dict[str, Any]:
    return {"instanceId": instance, "controller": owner, "owner": owner, "tapped": False, "definition": definition}


def _decision(kind: str, options: list[dict[str, Any]], **extra: Any) -> Decision:
    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": ME, "life": 20, "library": [], "hand": [_card("e1", ERASE, ME)], "battlefield": [], "graveyard": []},
        {"id": THEM, "life": 20, "library": [], "battlefield": [], "graveyard": [_card("o3", OX, THEM)],
         "hand": [_card("o1", OX, THEM), _card("o2", OX, THEM), _card("k1", ELK, THEM)]}]}
    return Decision("d", ME, {"id": "d", "kind": kind, "options": options, "playerId": ME,
                              "sourceCard": {"definition": ERASE}, **extra}, Game(game, ME))


def _planned(move: str) -> AdversarialPlannerAgent:
    agent = AdversarialPlannerAgent(_Stub())
    cast = _decision("priority", [{"id": "cast:e1", "kind": "castSpell", "cardInstanceId": "e1", "label": "Cast Test Name Hunt",
                                   "decisions": {}}])
    assert agent._matching(cast, build_petri_net([ERASE] * 10, [OX] * 10 + [ELK] * 10), Step(move))
    return agent


NAMES = _decision("resolutionChoice", [
    {"id": f"name:{i}", "kind": "chooseResolution", "cardInstanceId": "e1", "label": f"Choose {name}",
     "decisions": {"resolutionCardName": [name]}} for i, name in enumerate(("Elk", "Test Name Hunt", "Ox"))],
    choice={"decisionId": "resolutionCardName", "kind": "cardNameSelection"})
FOUND = _decision("resolutionChoice", [], choice={
    "decisionId": "searched", "kind": "cardSelection", "minimum": 0, "maximum": 3,
    "candidateCardInstanceIds": ["o3", "o1", "o2"]})


def test_it_names_the_plan_s_card_and_takes_every_copy_the_plan_takes() -> None:
    agent = _planned("cast:me:Test Name Hunt#named:Ox@hand")
    named = agent._planned_sacrifice(NAMES)
    assert named is not None and named.action_id == "name:2"
    taken = agent._planned_sacrifice(FOUND)
    assert taken is not None and set(taken.card_instance_ids or ()) == {"o1", "o2", "o3"}


def test_a_plan_on_the_graveyard_leaves_the_hand_alone() -> None:
    agent = _planned("cast:me:Test Name Hunt#named:Ox")
    assert agent._planned_sacrifice(NAMES) is not None
    taken = agent._planned_sacrifice(FOUND)
    assert taken is not None and list(taken.card_instance_ids or ()) == ["o3"]


def test_without_a_name_in_the_plan_the_follower_leaves_the_choice() -> None:
    assert _planned("cast:me:Test Name Hunt")._planned_sacrifice(NAMES) is None


def test_with_more_copies_than_it_may_take_the_hand_s_come_first() -> None:
    agent = _planned("cast:me:Test Name Hunt#named:Ox@hand")
    assert agent._planned_sacrifice(NAMES) is not None
    # the Engine lists the graveyard's copy first; the plan takes the two of the hand
    fewer = _decision("resolutionChoice", [], choice={**(FOUND.choice or {}), "maximum": 2})
    taken = agent._planned_sacrifice(fewer)
    assert taken is not None and set(taken.card_instance_ids or ()) == {"o1", "o2"}
