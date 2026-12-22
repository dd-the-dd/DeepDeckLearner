"""Playbook v3: A* in the card effect net, the plan's first step played, Playbook v2 as fallback."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)
from deepdeck_examples.effect_graph.search import NetSearch
from deepdeck_examples.net_planner import NetPlannerAgent
from deepdeck_learner.play_settings import playbook_variant, with_playbook_suffix

ME, THEM = "seat-1", "seat-2"


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


WURM = creature("Wurm", 5, 5)


class Stub(Agent):
    """Playbook v2's place: answers with the first legal action and counts its decisions."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        self.calls += 1
        self.last_decision_explanation = {"kind": "priority", "reason": "stub"}
        return decision.actions[0]


def observation(step: str, their_life: int, attackers: list[str] = ()) -> dict[str, Any]:
    wurm = {"instanceId": "w1", "controller": ME, "tapped": bool(attackers), "summoningSick": False,
            "definition": {"name": "Wurm", "typeLine": "Creature — Test", "power": 5, "toughness": 5}}
    return {"turnNumber": 3, "step": step, "activePlayer": 0,
            "combat": {"attackers": [{"attackerId": a} for a in attackers]},
            "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": [wurm],
                         "graveyard": [], "landPlaysRemaining": 0},
                        {"id": THEM, "life": their_life, "libraryCount": 40, "handCount": 3, "battlefield": [],
                         "graveyard": []}]}


def decision(kind: str, step: str, their_life: int, options: list[dict[str, Any]],
             attackers: list[str] = ()) -> Decision:
    raw = {"id": "d", "kind": kind, "options": options, "playerId": ME}
    return Decision("d", ME, raw, Game(observation(step, their_life, attackers), ME))


def test_the_search_finds_the_lethal_attack() -> None:
    net = build_petri_net([WURM], [creature("Bear", 2, 2)])
    marking = initial_marking(net, active="me", step="declareAttackers", life=20)
    marking.update({"bf:me:Wurm": 1, "creatures:me": 1, "attacks:me": 1, "startLife:opponent": 5})
    result = NetSearch(net, "me").search(marking, max_nodes=200, max_seconds=5)
    assert result.status == "found"
    assert result.plan[0].transition == "attack:me:Wurm"
    assert result.plan[-1].transition == "claim:me"


def test_v3_declares_the_planned_attacker_then_finishes_and_explains() -> None:
    agent = NetPlannerAgent(Stub(), max_nodes=200, max_ms=5000)
    agent.use_deck([{**WURM, "quantity": 1}])
    attack = {"id": "attack:w1", "kind": "declareAttacker", "label": "Attack with Wurm", "cardInstanceId": "w1",
              "attackerId": "w1", "targets": {"defender": {"player": {"playerId": THEM}}}}
    finish = {"id": "finish", "kind": "finishAttackers", "label": "Finish declaring attackers"}
    first = asyncio.run(agent.make_decision(decision("attackers", "declareAttackers", 5, [attack, finish])))
    assert first.action_id == "attack:w1"
    reason = str((agent.last_decision_explanation or {})["reason"])
    assert reason.startswith("Attack with Wurm, because this plan wins in")
    second = asyncio.run(agent.make_decision(decision("attackers", "declareAttackers", 5, [finish], ["w1"])))
    assert second.action_id == "finish"
    assert agent.counters["planned"] == 2 and agent.counters["fallback"] == 0


def test_v3_falls_back_to_playbook_v2_without_a_plan_and_counts_it() -> None:
    stub = Stub()
    agent = NetPlannerAgent(stub, max_nodes=3, max_ms=5000)
    agent.use_deck([{**WURM, "quantity": 1}])
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    response = asyncio.run(agent.make_decision(decision("priority", "precombatMain", 200, options)))
    assert response.action_id == "pass" and stub.calls == 1
    assert agent.counters["fallback"] == 1 and agent.counters["fallback.budget"] == 1
    assert (agent.last_decision_explanation or {})["netPlan"]["fallback"] == "budget"  # type: ignore[index]


def test_a_planner_error_falls_back_and_is_recorded() -> None:
    stub = Stub()
    agent = NetPlannerAgent(stub)
    agent.use_deck([{**WURM, "quantity": 1}])
    raw = observation("precombatMain", 5)
    raw["players"][0]["life"] = {"unexpected": "shape"}

    async def broken(decision: Decision) -> Any:
        raise ValueError("boom")

    agent._priority = broken  # type: ignore[method-assign]
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    decision_ = Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))
    assert asyncio.run(agent.make_decision(decision_)).action_id == "pass"
    assert agent.counters["fallback.error"] == 1 and agent.errors[0].startswith("ValueError: boom")


def test_a_malformed_integer_quantity_is_unknown() -> None:
    from deepdeck_examples.effect_graph.quantities import evaluate_quantity

    assert evaluate_quantity({"kind": "integer", "value": {"kind": "x"}}) is None
    assert evaluate_quantity({"kind": "integer", "value": 2}) == 2.0
    odd = {"name": "Odd", "typeLine": "Sorcery", "manaCost": "{1}", "rules": [
        {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"kind": "drawCards", "count": {"kind": "integer", "value": {"kind": "x"}},
             "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    assert build_petri_net([odd]).unclassified["quantity:integerNotANumber"] >= 1  # read as 1, no crash


def test_the_v3_seat_variant_is_named() -> None:
    assert playbook_variant("v3") == "v3"
    assert with_playbook_suffix("Tempo", "v3") == "Tempo · Playbook v3"
    assert with_playbook_suffix("Tempo · Playbook v3", "v3") == "Tempo · Playbook v3"
    assert with_playbook_suffix("Tempo · Playbook v3", "v1") == "Tempo · Playbook v3 · Playbook"


def test_an_ability_granted_to_a_creature_is_activated_from_that_creature() -> None:
    from test_effect_graph_petri_granted import BEAR, LESSON, WOLF

    from deepdeck_examples.effect_graph.search import Step

    net = build_petri_net([LESSON] * 10 + [BEAR] * 10, [WOLF] * 20)
    bear = {"instanceId": "b1", "controller": ME, "owner": ME, "definition": BEAR}
    raw = observation("precombatMain", 20)
    raw["players"][0]["battlefield"] = [bear]
    options = [{"id": "act", "kind": "activateAbility", "cardInstanceId": "b1", "label": "Activate Bear",
                "decisions": {"abilityRuleIndex": 3}},
               {"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    decision_ = Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))
    step = Step("act:me:Lesson:granted:0:0@Wolf@by:Bear")
    assert [a.id for a in NetPlannerAgent(Stub())._matching(decision_, net, step)] == ["act"]


def test_the_creature_the_plan_sacrifices_is_chosen_as_the_effect_resolves() -> None:
    from deepdeck_examples.effect_graph.search import Step

    offering = {"name": "Offering", "typeLine": "Sorcery", "manaCost": "{R}", "rules": [  # sacrifice a creature: its power to each player
        {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"kind": "sacrificePermanents", "bind": "actionResult:0", "count": {"kind": "integer", "value": 1},
             "player": {"kind": "controllerOf", "object": {"kind": "self"}},
             "where": {"kind": "cardTypeContains", "value": "Creature"}},
            {"kind": "dealDamage", "source": {"kind": "self"}, "recipient": {"kind": "eachPlayer"},
             "amount": {"kind": "powerOf", "object": {"kind": "singleBoundObject", "binding": "actionResult:0"}}}]}]}
    bear, wurm = creature("Bear", 2, 2), creature("Wurm", 5, 5)
    net = build_petri_net([offering] * 10 + [bear] * 5 + [wurm] * 5, [bear] * 20)
    assert "cast:me:Offering~Wurm" in net.transitions
    raw = observation("precombatMain", 20)
    raw["players"][0]["hand"] = [{"instanceId": "o1", "definition": offering}]
    raw["players"][0]["battlefield"].append({"instanceId": "b1", "controller": ME, "definition": bear})
    cast = Decision("d", ME, {"id": "d", "kind": "priority", "playerId": ME, "options": [
        {"id": "cast", "kind": "castSpell", "cardInstanceId": "o1", "label": "Cast Offering from hand"}]}, Game(raw, ME))
    agent = NetPlannerAgent(Stub())
    assert [a.id for a in agent._matching(cast, net, Step("cast:me:Offering~Wurm"))] == ["cast"]
    options = [{"id": f"pick-{i}", "kind": "chooseResolution", "label": f"Choose {i}",
                "decisions": {"sacrificePermanents": [i]}} for i in ("b1", "w1")]
    choice = Decision("r", ME, {"id": "r", "kind": "resolutionChoice", "playerId": ME, "options": options},
                      Game(raw, ME))
    assert asyncio.run(agent.make_decision(choice)).action_id == "pick-w1"  # the Wurm, not the cheaper Bear
    agent._matching(cast, net, Step("cast:me:Offering~Wurm"))
    selection = Decision("s", ME, {"id": "s", "kind": "resolutionChoice", "playerId": ME, "options": options,
                                   "choice": {"kind": "cardSelection", "decisionId": "sacrificePermanents",
                                              "candidateCardInstanceIds": ["b1", "w1"], "minimum": 1, "maximum": 1}},
                         Game(raw, ME))
    assert asyncio.run(agent.make_decision(selection)).card_instance_ids == ["w1"]  # answered with its card
    # two copies of the card, one tapped: the one in the state the plan's step sacrifices it in
    raw["players"][0]["battlefield"].append({"instanceId": "w2", "controller": ME, "tapped": True,
                                             "summoningSick": False, "definition": wurm})
    copies = [{"id": f"pick-{i}", "kind": "chooseResolution", "label": f"Choose {i}",
               "decisions": {"sacrificePermanents": [i]}} for i in ("w1", "w2")]
    agent._matching(cast, net, Step("cast:me:Offering~Wurm@tapped"))
    choice = Decision("r", ME, {"id": "r", "kind": "resolutionChoice", "playerId": ME, "options": copies},
                      Game(raw, ME))
    assert asyncio.run(agent.make_decision(choice)).action_id == "pick-w2"
    assert agent.counters["line.sacrificeState"] == 0


def test_an_opponent_s_card_i_control_keeps_its_rules_in_the_net() -> None:
    raider = {**creature("Raider", 2, 2), "rules": [  # whenever this attacks, its controller gains 1 life
        {"kind": "triggeredAbility", "source": {"kind": "self"}, "event": {"kind": "declaredAttacker", "object": {"kind": "self"}},
         "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
                      "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    raw = observation("precombatMain", 20)
    raw["players"][0]["battlefield"].append({"instanceId": "r1", "controller": ME, "owner": THEM, "definition": raider})
    agent = NetPlannerAgent(Stub())
    agent._set_deck([creature("Wurm", 5, 5)] * 20)
    net, _ = agent._net(Decision("d", ME, {"id": "d", "kind": "priority", "playerId": ME, "options": []}, Game(raw, ME)))
    assert "trigger:opponent:Raider:0" in net.transitions  # its rules are its owner's


def test_the_cards_of_a_library_shown_to_me_are_in_the_net_and_drawn() -> None:
    # their whole library is shown, and the card on top is in no other zone
    raw = observation("precombatMain", 20)
    del raw["players"][1]["libraryCount"]
    raw["players"][1]["library"] = [
        {"instanceId": f"l{i}", "controller": THEM, "owner": THEM, "definition": creature(name, 2, 2)}
        for i, name in enumerate(["Invented Under", "Invented Under", "Invented Top"])]  # the top last
    agent = NetPlannerAgent(Stub())
    agent._set_deck([creature("Wurm", 5, 5)] * 20)
    net, _ = agent._net(Decision("d", ME, {"id": "d", "kind": "priority", "playerId": ME, "options": []}, Game(raw, ME)))
    marking = net.settle(marking_from_decision(net, {"playerId": ME, "observation": raw}))
    marking["drawReq:opponent"] = 2
    draws = [t.id for t in net.enabled_transitions(marking) if t.kind == "draw"]
    assert draws == ["draw:opponent:Invented Top@top"]
    after = net.fire(marking, draws[0])
    assert [t.id for t in net.enabled_transitions(after) if t.kind == "draw"] == ["draw:opponent:Invented Under@top"]


def _net_and_marking(raw: dict[str, Any], deck: list[dict[str, Any]]) -> tuple[Any, dict[str, float]]:
    agent = NetPlannerAgent(Stub())
    agent._set_deck(deck)
    net, _ = agent._net(Decision("d", ME, {"id": "d", "kind": "priority", "playerId": ME, "options": []}, Game(raw, ME)))
    return net, net.settle(marking_from_decision(net, {"playerId": ME, "observation": raw}, decks={"me": deck}))


def test_a_card_shown_only_in_the_opponent_s_hand_can_be_played() -> None:
    raw = observation("precombatMain", 20)
    raw["players"][1]["hand"] = [
        {"instanceId": "h1", "owner": THEM, "definition": creature("Invented Shown", 2, 2)},
        {"instanceId": "hidden:h2", "owner": THEM, "definition": {"name": "Hidden card"}}]
    net, marking = _net_and_marking(raw, [creature("Wurm", 5, 5)] * 20)
    assert marking["hand:opponent"] == 2 and marking["hand:opponent:Invented Shown"] == 1
    assert "cast:opponent:Invented Shown" in net.transitions
    assert not any("Hidden card" in place for place in net.places)


def test_a_card_of_mine_that_my_list_lacks_can_be_played() -> None:
    raw = observation("precombatMain", 20)
    raw["players"][0]["hand"] = [{"instanceId": "h1", "owner": ME, "definition": creature("Invented Outsider", 2, 2)}]
    net, marking = _net_and_marking(raw, [creature("Wurm", 5, 5)] * 20)
    assert marking["hand:me:Invented Outsider"] == 1 and "cast:me:Invented Outsider" in net.transitions
    # a card of my list shown by its front face alone is no card from outside
    raw["players"][0]["hand"] = [{"instanceId": "s1", "owner": ME, "definition": {**SQUIRE, "name": "Squire"}}]
    net, marking = _net_and_marking(raw, [SQUIRE] * 20)
    assert marking["hand:me:Squire // Errand"] == 1 and "me:Squire" not in net.cards


SQUIRE: dict[str, Any] = {  # a 2/2 with an Adventure: its controller gains 2 life
    "name": "Squire // Errand", "typeLine": "Creature — Test // Sorcery — Adventure", "manaCost": "{1}{W} // {W}",
    "power": "2", "toughness": "2",
    "rules": [{"kind": "adventureSpell", "spell": {
        "name": "Errand", "manaCost": "{W}", "typeLine": "Sorcery — Adventure",
        "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
                   "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 2},
                                "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}}]}


def squire_decision() -> Decision:
    """The Engine calls the card by its front face only, and offers both of its casts."""
    raw = observation("precombatMain", 20)
    raw["players"][0]["hand"] = [{"instanceId": "s1", "definition": {**SQUIRE, "name": "Squire"}}]
    options = [{"id": "adventure", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast Errand from hand",
                "decisions": {"castSourceZone": "hand", "castAsAdventure": True}},
               {"id": "creature", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast Squire from hand",
                "decisions": {"castSourceZone": "hand", "castAsAdventure": False}},
               {"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))


def test_a_card_the_engine_calls_by_its_front_face_matches_each_of_its_casts() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net = build_petri_net([SQUIRE] * 20, [WURM] * 20)
    agent = NetPlannerAgent(Stub())
    assert net.transitions["cast:me:Errand"].provenance["faceOf"] == "Squire // Errand"
    assert [a.id for a in agent._matching(squire_decision(), net, Step("cast:me:Errand"))] == ["adventure"]
    assert [a.id for a in agent._matching(squire_decision(), net, Step("cast:me:Squire // Errand"))] == ["creature"]
