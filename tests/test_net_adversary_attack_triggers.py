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


def _may(agent: AdversarialPlannerAgent, stack_id: str, about: str, seen: int) -> str | None:
    """The answer to the Chief's "you may" about the card `about`, its trigger seen on the stack before."""
    def event(k: int) -> dict[str, Any]:
        return {"sequence": k, "kind": "triggeredAbilityResolved", "playerId": ME, "cardInstanceId": "c1",
                "detail": {"stackId": f"stack:{k}"}}

    options = [{"id": f"may-{done}", "kind": "chooseResolution", "label": label,
                "decisions": {"performOptionalAction": done}}
               for done, label in ((False, "Decline the optional action"), (True, "Perform the optional action"))]
    asked = _asks(f"optionalAction:{stack_id}:9", _card("c1", CHIEF, "battlefield"), options)
    asked.game.raw["events"] = [event(k) for k in range(1, seen + 1)]
    asked.game.raw["stack"] = [{"id": stack_id, "decisions": {"triggeringCardIdentity": f"object:incarnation:7:{about}"}}]
    agent._note_resolved(asked)  # the stack as it was before the trigger resolved
    asked.game.raw["stack"] = []
    answer = agent._planned_optional(asked)
    return answer.action_id if answer else None


def _optional_trigger(about: str) -> list[Transition]:
    return [Transition(f"trigger:me:Chief:1@{about}{suffix}", "trigger", "me", "Chief",
                       provenance={"card": "Chief", "eventCard": about, **({"declined": True} if suffix else {})})
            for suffix in ("", ":declined")]


def test_an_optional_action_is_done_when_the_plan_does_it_for_that_card() -> None:
    accepts, declines = _optional_trigger("Scout")
    agent = _after_attacks(Transition("trigger:me:Oaf:0", "trigger", "me", "Oaf", provenance={"card": "Oaf"}), accepts)
    assert agent._rest is not None
    agent._rest[0].add(declines)
    # the plan's step is about the Scout: the trigger about the Oaf is declined, and leaves it there
    assert _may(agent, "stack:1", "o2", seen=0) == "may-False"
    assert _may(agent, "stack:2", "s2", seen=1) == "may-True"
    assert [s.transition for s in agent._rest[1]] == ["trigger:me:Oaf:0"]
    assert agent.counters["planned.optional"] == 1 and agent.counters["planned.optionalUnplanned"] == 1


def test_an_optional_action_the_net_does_not_know_is_left_to_the_fallback() -> None:
    accepts, _ = _optional_trigger("Scout")
    agent = _after_attacks(Transition("trigger:me:Oaf:0", "trigger", "me", "Oaf", provenance={"card": "Oaf"}), accepts)
    assert _may(agent, "stack:1", "s2", seen=0) is None


def test_a_planned_attack_the_engine_does_not_offer_is_reported_and_drops_the_line() -> None:
    net = build_petri_net([CHIEF] * 10 + [OAF] * 10, [OAF] * 20)
    agent = AdversarialPlannerAgent(_Stub())
    plan = [Step("attack:me:Chief"), Step("attack:me:Oaf", 2), Step("pass:me:declareAttackers")]
    agent._search = lambda decision: (net, SearchResult("found", plan))  # type: ignore[method-assign]
    agent._line = {"net": net, "verified": True}

    def attackers(*names: str) -> Decision:
        actions = [{"id": n, "kind": "declareAttacker", "label": n, "cardInstanceId": n} for n in names]
        game = _asks("x", _card("c1", CHIEF, "battlefield"), []).game
        return Decision("attackers:3", ME, {"id": "attackers:3", "kind": "attackers", "playerId": ME, "options": [
            *actions, {"id": "finish", "kind": "finishAttackers", "label": "Finish declaring attackers"}]}, game)

    assert asyncio.run(agent._combat_step(attackers("c1", "o1"))).action_id == "c1"
    assert agent._line is not None and not agent.divergences
    assert asyncio.run(agent._combat_step(attackers())).action_id == "finish"
    assert agent._line is None
    assert [(d["quantity"], d["predicted"], d["observed"]) for d in agent.divergences] == [("attack:me:Oaf", 1.0, 0.0)] * 2
    assert agent.counters["combat.undeclared.attackers"] == 2 and agent.counters["line.mismatch"] == 1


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
