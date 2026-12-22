"""Triggers read from hand-built Engine IR: one that returns its own permanent to hand, the subtype
its event asks of the entering card, the mana it asks as it resolves, the number its controller
chooses to pay; and the follower's answers to the Engine's payment choices."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
DRAW = {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}
CHOSEN = {"kind": "decisionResult", "decisionId": "xValue"}


def _card(name: str, type_line: str, cost: str, *rules: dict[str, Any], power: str = "2",
          toughness: str = "2") -> dict[str, Any]:
    body = {"power": power, "toughness": toughness} if "Creature" in type_line else {}
    return {"name": name, "typeLine": type_line, "manaCost": cost, "rules": list(rules), **body}


def _trigger(event: dict[str, Any], *effects: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": event, "effects": list(effects)}


def _may_pay(cost: dict[str, Any], *effects: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "optionalPayCostPerformEffects", "player": YOU, "cost": {"kind": "payMana", **cost},
            "effects": list(effects), "declineEffects": []}


BANNER = _card("Test Banner", "Enchantment", "{W}", _trigger(
    {"kind": "permanentEntered", "player": YOU, "where": {"kind": "subtypeContains", "value": "Sigil"}},
    {"kind": "returnToOwnersHand", "object": SELF}))
SIGIL = _card("Test Sigil", "Enchantment — Sigil", "{W}")
CHARM = _card("Test Charm", "Enchantment — Glyph", "{W}")
OGRE = _card("Test Ogre", "Creature — Ogre", "{2}{R}")
SCRIBE = _card("Test Scribe", "Creature — Human", "{1}{U}",
               _trigger({"kind": "declaredAttacker", "object": SELF}, _may_pay({"manaCost": "{2}"}, DRAW)))
GREETER = _card("Test Greeter", "Creature — Human", "{U}",
                _trigger({"kind": "enterBattlefield", "object": SELF}, _may_pay({"manaCost": "{1}"}, DRAW)))
RAISER = _card("Test Raiser", "Creature — Human", "{1}{B}", _trigger(
    {"kind": "declaredAttacker", "object": SELF},
    {"kind": "chooseNumber", "id": "xValue", "player": YOU, "minimum": {"kind": "integer", "value": 0},
     "maximum": {"kind": "potentialMana", "player": YOU}},
    _may_pay({"genericAmount": CHOSEN}, {
        "kind": "createReflexiveTrigger", "source": SELF, "controller": YOU, "ability": {
            "kind": "triggeredAbility", "source": SELF,
            "event": {"kind": "reflexiveTriggerCreated", "object": SELF},
            "declaration": {"kind": "castingDeclaration", "decisions": [{
                "kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                "candidates": {"kind": "cards", "zone": {"kind": "graveyard", "player": YOU}, "where": {
                    "kind": "and", "operands": [
                        {"kind": "cardTypeContains", "value": "Creature"},
                        {"kind": "compare", "operator": "==", "right": CHOSEN,
                         "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}}]}}}]},
            "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "target"},
                         "to": {"kind": "battlefield", "player": YOU, "tapped": False}}]}})))
# mana value 4, toughness 1: the number paid is compared with the first, not the second
WISP = _card("Test Wisp", "Creature — Spirit", "{3}{B}", power="1", toughness="1")


def _net_at(*cards: dict[str, Any], **tokens: float) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([c for c in cards for _ in range(4)], [OGRE] * 4)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({p.replace("__", ":").replace("_", " "): n for p, n in tokens.items()})
    return net, marking


def _triggers(net: Any, card: str) -> list[Any]:
    return [t for t in net.transitions.values() if t.kind == "trigger" and t.side == "me" and t.card == card]


def _cast(net: Any, marking: dict[str, float], card: str) -> dict[str, float]:
    return net.fire({**marking, f"hand:me:{card}": 1, "hand:me": 1, "mana:me": 1, "mana:me:W": 1, "mana:me:U": 1},
                    f"cast:me:{card}")


def test_a_trigger_on_a_subtype_entering_waits_for_a_card_of_that_subtype() -> None:
    net, marking = _net_at(BANNER, SIGIL, CHARM, perms__me=1, bf__me__Test_Banner=1)
    waiting = _triggers(net, "Test Banner")[0].inputs[0][0]
    assert _cast(net, marking, "Test Sigil").get(waiting) == 1
    assert not _cast(net, marking, "Test Charm").get(waiting)


def test_a_trigger_returning_itself_moves_its_own_permanent_and_targets_nothing() -> None:
    net, marking = _net_at(BANNER, SIGIL, perms__me=1, bf__me__Test_Banner=1, perms__opponent=1,
                           creatures__opponent=1, bf__opponent__Test_Ogre=1)
    moves = _triggers(net, "Test Banner")
    waiting = moves[0].inputs[0][0]
    assert not any("target" in t.provenance or "opponent" in place for t in moves for place, _ in t.outputs)
    after = net.settle({**marking, waiting: 1})  # nothing to choose: it resolves by itself
    assert after.get("hand:me:Test Banner") == 1 and not after.get("bf:me:Test Banner")
    assert after.get("bf:opponent:Test Ogre") == 1 and not after.get(waiting)
    gone = net.settle({**marking, waiting: 1, "bf:me:Test Banner": 0, "perms:me": 0})
    assert not gone.get("hand:me:Test Banner") and not gone.get(waiting)


def test_mana_a_trigger_asks_as_it_resolves_is_paid() -> None:
    net, marking = _net_at(SCRIBE)
    waiting = _triggers(net, "Test Scribe")[0].inputs[0][0]
    pays = [t for t in _triggers(net, "Test Scribe") if not t.provenance.get("declined")]
    declines = [t for t in _triggers(net, "Test Scribe") if t.provenance.get("declined")]
    poor, rich = {**marking, waiting: 1}, {**marking, waiting: 1, "mana:me": 2, "mana:me:U": 2}
    assert pays and not any(net.enabled(poor, t) for t in pays)
    assert any(net.enabled(poor, t) for t in declines)
    paid = net.fire(rich, next(t for t in pays if net.enabled(rich, t)))
    assert not paid.get("mana:me") and not paid.get(waiting)


def test_mana_an_enter_trigger_asks_is_no_part_of_the_cast() -> None:
    net, marking = _net_at(GREETER)
    entered = _cast(net, marking, "Test Greeter")  # {U} alone
    waiting = [t for t in _triggers(net, "Test Greeter") if entered.get(t.inputs[0][0])]
    assert any(t.provenance.get("declined") for t in waiting)
    entered = {**entered, "mana:me": 0, "mana:me:U": 0, "mana:me:W": 0}
    assert all(t.provenance.get("declined") for t in waiting if net.enabled(entered, t))


def test_a_number_chosen_to_pay_is_paid_and_is_the_mana_value_of_the_card_returned() -> None:
    net, marking = _net_at(RAISER, WISP, gy__me=1, gy__me__Test_Wisp=1)
    moves = _triggers(net, "Test Raiser")
    waiting = moves[0].inputs[0][0]
    returns = [t for t in moves if t.provenance.get("picks") == "Test Wisp"]
    assert {t.provenance.get("chosen") for t in returns} == {4}
    three = {**marking, waiting: 1, "mana:me": 3, "mana:me:B": 3}
    assert not any(net.enabled(three, t) for t in returns)
    four = {**marking, waiting: 1, "mana:me": 4, "mana:me:B": 4}
    after = net.fire(four, next(t for t in returns if net.enabled(four, t)))
    assert not after.get("mana:me") and not after.get("gy:me:Test Wisp")


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def _choice(request: str, options: list[dict[str, Any]], **extra: Any) -> Decision:
    game = {"turnNumber": 3, "step": "declareAttackers", "activePlayer": 0, "stack": [],
            "players": [{"id": seat, "life": 20, "library": [], "hand": [], "battlefield": [], "graveyard": []}
                        for seat in ("seat-1", "seat-2")]}
    return Decision(request, "seat-1", {"id": request, "kind": "resolutionChoice", "options": options,
                                        "playerId": "seat-1", "sourceCard": {"definition": RAISER}, **extra},
                    Game(game, "seat-1"))


def test_the_follower_pays_the_number_the_plan_pays_or_declines_as_it_does() -> None:
    net, _ = _net_at(RAISER, WISP)
    pays = next(t for t in _triggers(net, "Test Raiser") if t.provenance.get("chosen") == 4)
    declines = next(t for t in _triggers(net, "Test Raiser") if t.provenance.get("declined"))
    move = next(t for t in net.transitions.values() if t.kind == "attack" and t.card == "Test Raiser" and t.side == "me")
    options = [{"id": "optionalPayment:s:decline", "kind": "declinePayment", "label": "Decline payment"},
               {"id": "optionalPayment:s:pay", "kind": "chooseResolution", "label": "Pay {4}"}]
    for planned, number, answer in ((pays, 4, "optionalPayment:s:pay"), (declines, 0, "optionalPayment:s:decline")):
        agent = AdversarialPlannerAgent(_Stub())
        plan = [Step(move.id), Step(planned.id)]
        assert agent._first_action(net, plan) is plan[0]
        assert [card for _, card, _, _ in agent._trigger_aims] == (["Test Wisp"] if planned is pays else [])
        asked = _choice("resolution:s:xValue", [], choice={"kind": "numberSelection", "minimum": 0, "maximum": 5})
        assert agent._planned_payment(asked) is not None
        assert agent._explanation["choice"] == str(number)
        response = agent._planned_payment(_choice("optionalPayment:s", options))
        assert response is not None and answer in str(response)
        assert not agent._payments


def test_a_number_asked_with_the_card_s_id_alone_is_the_plan_s() -> None:
    # the Engine shows no source card on that request, and the creature may be in the graveyard by then
    net, _ = _net_at(RAISER, WISP)
    pays = next(t for t in _triggers(net, "Test Raiser") if t.provenance.get("chosen") == 4)
    move = next(t for t in net.transitions.values() if t.kind == "attack" and t.card == "Test Raiser" and t.side == "me")
    agent = AdversarialPlannerAgent(_Stub())
    plan = [Step(move.id), Step(pays.id)]
    assert agent._first_action(net, plan) is plan[0]
    asked = _choice("resolution:s:xValue", [], choice={"kind": "numberSelection", "minimum": 0, "maximum": 5},
                    sourceCard=None, sourceCardInstanceId="seat-1:raiser:1")
    assert agent._planned_payment(asked) is None  # a card nobody sees: not answered from the plan
    asked.game.raw["players"][0]["graveyard"].append({"instanceId": "seat-1:raiser:1", "definition": RAISER})
    seen = Decision(asked.request_id, "seat-1", asked.raw, Game(asked.game.raw, "seat-1"))
    assert agent._planned_payment(seen) is not None and agent._explanation["choice"] == "4"


def test_the_plans_own_mana_pays_for_a_trigger_that_resolves_after_a_response() -> None:
    """A spell paid by a tap is cast while the trigger waits; the trigger is then paid with the lands
    the plan taps for it, not with those the Engine would choose."""
    swamp, forest = (_card(name, f"Basic Land — {kind}", "") for name, kind in (("Swamp", "Swamp"), ("Forest", "Forest")))
    trick = _card("Test Trick", "Instant", "{G}", {"kind": "spellAbility", "source": SELF, "effects": [DRAW]})
    net, _ = _net_at(RAISER, WISP, swamp, forest, trick)
    pays = next(t for t in _triggers(net, "Test Raiser") if t.provenance.get("chosen") == 4)
    cast = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Test Trick" and t.side == "me")
    taps = {t.card or t.id: t for t in net.transitions.values() if t.kind == "mana" and t.side == "me"}
    black = next(t for name, t in taps.items() if "Swamp" in name)
    agent = AdversarialPlannerAgent(_Stub())
    agent._line = {"net": net}
    trigger = {"abilityKind": "triggeredAbility", "controller": "seat-1", "card": {"definition": RAISER}}
    spell = {"controller": "seat-1", "card": {"definition": trick}}

    def asks(stack: list[dict[str, Any]]) -> Decision:
        lands = [{"instanceId": i, "controller": "seat-1", "owner": "seat-1", "tapped": False, "definition": d}
                 for i, d in (("f1", forest), ("s1", swamp))]
        game = {"turnNumber": 3, "step": "declareAttackers", "activePlayer": 0, "stack": stack,
                "players": [{"id": "seat-1", "life": 20, "library": [], "hand": [], "battlefield": lands, "graveyard": []},
                            {"id": "seat-2", "life": 20, "library": [], "hand": [], "battlefield": [], "graveyard": []}]}
        options = [{"id": "pass", "kind": "passPriority", "label": "Pass"},
                   *({"id": f"tap-{i}", "kind": "activateAbility", "cardInstanceId": i, "label": f"Tap {i}",
                      "decisions": {"manaAbility": True, "manaProduced": [colour]}} for i, colour in (("f1", "G"), ("s1", "B")))]
        return Decision("d", "seat-1", {"id": "d", "kind": "priority", "options": options, "playerId": "seat-1"},
                        Game(game, "seat-1"))

    def answer(stack: list[dict[str, Any]]) -> str | None:
        return asyncio.run(agent._priority(asks(stack))).action_id

    # the cast's own tap is made: what is left of the move is the cast, the rest comes after it
    agent._later = [Step(black.id), Step(black.id), Step(pays.id), Step("pass:me:declareAttackers")]
    plan = [Step(cast.id)]
    assert agent._first_action(net, plan) is plan[0]
    assert [number for *_, number in agent._payments] == [4]
    assert [card for _, card, _, _ in agent._trigger_aims] == ["Test Wisp"]
    agent._held_line = lambda decision, stack: False  # type: ignore[method-assign]
    assert answer([trigger, spell]) == "pass"  # my spell resolves first
    assert [answer([trigger]) for _ in range(3)] == ["tap-s1", "tap-s1", "pass"]
    assert agent.counters["pay.trigger"] == 2
