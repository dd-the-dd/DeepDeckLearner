"""The follower makes the choices the plan made: the delve count and the cards it exiles, the order
of triggers put on the stack at once, a copy's new target, the exact targets of a spell aimed at
one card, and the player each mode of a modal spell is aimed at. With no line, an answer to the
opponent's stack is played only when the expectimax values it above passing, and Playbook v2's
move the net cannot map is not paid for when no move gains anything."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.petri import Transition, build_petri_net, const
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}


class Stub(Agent):
    """Playbook v2's place: the first legal action."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        self.calls += 1
        self.last_decision_explanation = {"kind": "priority", "reason": "stub"}
        return decision.actions[0]


def _card(name: str, type_line: str = "Instant", cost: str = "{1}", power: int = 1, toughness: int = 1,
          rules: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": type_line, "manaCost": cost, "power": str(power),
            "toughness": str(toughness), "rules": rules or []}


def _creature(name: str, power: int = 2, toughness: int = 2) -> dict[str, Any]:
    return _card(name, "Creature — Test", "{1}", power, toughness)


HEAP, PEBBLE, SHARD, CHIP = _card("Heap"), _card("Pebble"), _card("Shard"), _card("Chip")
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, BEAR, OX, ELK = _creature("Wurm", 5, 5), _creature("Bear"), _creature("Ox"), _creature("Elk")


def _instance(instance: str, definition: dict[str, Any], controller: str = ME, **extra: Any) -> dict[str, Any]:
    return {"instanceId": instance, "controller": controller, "owner": controller, "tapped": False,
            "summoningSick": False, "definition": definition, **extra}


def _game(hand: list[dict[str, Any]] = (), battlefield: list[dict[str, Any]] = (),  # type: ignore[assignment]
          graveyard: list[dict[str, Any]] = (), theirs: list[dict[str, Any]] = (),  # type: ignore[assignment]
          stack: list[dict[str, Any]] = (), their_life: int = 20) -> dict[str, Any]:  # type: ignore[assignment]
    return {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": list(stack),
            "players": [{"id": ME, "life": 20, "library": [], "hand": list(hand), "battlefield": list(battlefield),
                         "graveyard": list(graveyard), "landPlaysRemaining": 0},
                        {"id": THEM, "life": their_life, "libraryCount": 40, "handCount": 0,
                         "battlefield": list(theirs), "graveyard": []}]}


def _decision(kind: str, options: list[dict[str, Any]], game: dict[str, Any], request: str = "d",
              **extra: Any) -> Decision:
    return Decision(request, ME, {"id": request, "kind": kind, "options": options, "playerId": ME, **extra},
                    Game(game, ME))


def _with(net: Any, transition: Transition) -> Any:
    for place, _ in [*transition.inputs, *transition.reads, *transition.outputs]:
        net.place(place, "test", "me")
    net.add(transition)
    return net


def _move(tid: str, kind: str, card: str | None, **provenance: Any) -> Transition:
    inputs = provenance.pop("inputs", [])
    reads = provenance.pop("reads", [])
    return Transition(tid, kind, "me", card, tid, inputs=inputs, reads=reads,
                      provenance={**({"card": card} if card else {}), **provenance})


# -- delve ---------------------------------------------------------------------------------------------


DIGGER = _card("Digger", "Creature — Mole", "{5}{B}", 5, 5,
               rules=[{"kind": "keywordAbility", "ability": {"kind": "delve"}, "source": SELF}])


def test_a_delve_cast_maps_to_the_option_exiling_the_planned_count() -> None:
    net = _with(build_petri_net([MOUNTAIN]), _move("cast:me:Digger+delve2", "cast", "Digger", delve=2,
                                                   inputs=[("hand:me:Digger", const(1))]))
    options = [{"id": f"cast:a1:{k}", "kind": "castSpell", "cardInstanceId": "a1", "label": f"Delve {k}",
                "decisions": {"castSourceZone": "hand", "delveCardsCount": k}} for k in (3, 2)]
    decision = _decision("priority", options, _game(hand=[_instance("a1", DIGGER)]))
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision, net, Step("cast:me:Digger+delve2"))] == ["cast:a1:2"]


def test_delve_exiles_the_planned_cards_and_spares_the_ones_a_later_step_takes_back() -> None:
    net = build_petri_net([MOUNTAIN])
    plan = [Step("cast:me:Digger+delve3"), Step("delve:me:Heap"), Step("delve:me:spare?", times=2),
            Step("pass:me:main1"), Step("cast:me:Raise@Pebble")]
    _with(net, _move("cast:me:Digger+delve3", "cast", "Digger", delve=3, inputs=[("hand:me:Digger", const(1))]))
    _with(net, _move("delve:me:Heap", "delve", "Heap", delves="Heap", inputs=[("gy:me:Heap", const(1))]))
    _with(net, _move("delve:me:spare?", "delve", None, inputs=[("gy:me", const(1))]))
    _with(net, _move("cast:me:Raise@Pebble", "cast", "Raise", inputs=[("gy:me:Pebble", const(1))]))
    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0]
    graveyard = [_instance("p1", PEBBLE), _instance("h1", HEAP), _instance("s1", SHARD), _instance("c1", CHIP)]
    candidates = ["p1", "h1", "s1", "c1"]
    choice = {"kind": "cardSelection", "decisionId": "delveCards", "candidateCardInstanceIds": candidates,
              "minimum": 3, "maximum": 3}
    options = [{"id": f"castingCost:a1:delveCards:{k}", "kind": "chooseResolution", "label": "Exile",
                "decisions": {"delveCards": [c for c in candidates if c != left]}}
               for k, left in enumerate(reversed(candidates))]
    decision = _decision("resolutionChoice", options, _game(graveyard=graveyard),
                         request="castingCost:a1:delveCards", choice=choice)
    response = asyncio.run(agent.make_decision(decision))
    assert sorted(response.card_instance_ids or []) == ["c1", "h1", "s1"]  # never Pebble, which Raise takes back
    assert agent.counters["planned.delve"] == 1


# -- the order of triggers put on the stack at once ----------------------------------------------------


def test_the_trigger_whose_step_comes_first_in_the_plan_resolves_first() -> None:
    net = build_petri_net([MOUNTAIN])
    _with(net, _move("cast:me:Glider@alt0", "cast", "Glider", inputs=[("hand:me:Glider", const(1))]))
    _with(net, _move("trigger:me:Glider:evoke", "trigger", "Glider", sacrifices="Glider",
                     inputs=[("evoked:me:Glider", const(1))]))
    _with(net, _move("draw:me:Heap@top", "draw", "Heap", inputs=[("drawReq:me", const(1))]))
    plan = [Step("cast:me:Glider@alt0"), Step("trigger:me:Glider:evoke"), Step("draw:me:Heap@top")]
    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0]
    labels = ["Resolve first: Glider: drawCards", "Resolve first: Glider: sacrificePermanent"]
    options = [{"id": f"triggerOrder:stack:{5 - k}", "kind": "chooseResolution", "label": label}
               for k, label in enumerate(labels)]
    choice = {"kind": "optionSelection", "decisionId": "triggerOrder:stack:5", "options": labels}
    decision = _decision("resolutionChoice", options, _game(), request="triggerOrder:stack:5", choice=choice)
    assert asyncio.run(agent.make_decision(decision)).action_id == "triggerOrder:stack:4"
    assert agent.counters["planned.triggerOrder"] == 1


def test_a_trigger_that_has_resolved_is_no_longer_in_the_plan() -> None:
    net = build_petri_net([MOUNTAIN])
    for name, tid in (("Glider", "cast:me:Glider"), ("Heap", "trigger:me:Heap:0"), ("Shard", "trigger:me:Shard:0")):
        _with(net, _move(tid, tid.split(":")[0], name, inputs=[(f"test:{tid}", const(1))]))
    plan = [Step("cast:me:Glider"), Step("trigger:me:Heap:0"), Step("trigger:me:Shard:0"), Step("trigger:me:Heap:0")]
    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0]
    agent._resolved_before = 4
    labels = ["Resolve first: Heap: gainLife", "Resolve first: Shard: gainLife", "Resolve first: Shard: gainLife"]
    options = [{"id": f"triggerOrder:stack:{k}", "kind": "chooseResolution", "label": label}
               for k, label in enumerate(labels)]
    choice = {"kind": "optionSelection", "decisionId": "triggerOrder:stack:5", "options": labels}
    game = {**_game(battlefield=[_instance("h1", HEAP)]), "events": [
        {"kind": "triggeredAbilityResolved", "playerId": ME, "cardInstanceId": "h1", "sequence": 5}]}
    decision = _decision("resolutionChoice", options, game, request="triggerOrder:stack:5", choice=choice)
    # the first Heap trigger is done: Shard's come next, either of the two
    assert asyncio.run(agent.make_decision(decision)).action_id == "triggerOrder:stack:1"


# -- a copy's new target ---------------------------------------------------------------------------------


def test_a_copy_of_my_spell_takes_the_new_target_the_plan_aims_it_at() -> None:
    net = build_petri_net([MOUNTAIN, WURM], [BEAR])
    variant = "cast:me:Hex@Bear"
    _with(net, _move(variant, "cast", "Hex", target="Bear", inputs=[("hand:me:Hex", const(1))],
                     reads=[("bf:opponent:Bear", const(1))]))
    _with(net, _move("cast:me:Flicker@Mirror", "cast", "Flicker", inputs=[("hand:me:Flicker", const(1))]))
    copy = f"trigger:me:Mirror:copy~{variant}~kept:me:Hex"
    _with(net, _move(copy, "trigger", "Mirror", target="Bear", path="copyStackItem", copies="kept:me:Hex",
                     inputs=[("trig:me:Mirror:copy0", const(1))], reads=[("bf:opponent:Bear", const(1))]))
    plan = [Step("cast:me:Flicker@Mirror"), Step(copy), Step("pass:me:main1")]
    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0]
    hex = _card("Hex")
    options = [{"id": f"resolve:stack:5:chooseOption:{k}", "kind": "chooseResolution", "label": f"Choose {i}",
                "cardInstanceId": "copy:spell:o1:4", "decisions": {"chooseOption:stack:5": [f"permanent:{i}"]}}
               for k, i in enumerate(("w1", "b1"))]
    decision = _decision("resolutionChoice", options,
                         _game(battlefield=[_instance("w1", WURM)], theirs=[_instance("b1", BEAR, THEM)]),
                         request="resolution:stack:5", sourceCardInstanceId="copy:spell:o1:4",
                         sourceCard={"definition": hex},
                         choice={"kind": "optionSelection", "decisionId": "chooseOption:stack:5",
                                 "options": ["permanent:w1", "permanent:b1"], "prompt": "Choose a legal target."})
    assert asyncio.run(agent.make_decision(decision)).action_id == "resolve:stack:5:chooseOption:1"
    assert agent.counters["planned.copyTarget"] == 1


# -- the exact targets of a spell aimed at one card -------------------------------------------------------


def _target(decision_id: str, candidates: dict[str, Any], minimum: int, maximum: int) -> dict[str, Any]:
    return {"kind": "chooseTargets", "id": decision_id, "candidates": candidates, "minimum": minimum,
            "maximum": maximum}


CREATURES = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}
SPLINTER = {  # 3 damage to one target creature, and 1 to each of up to two other target creatures
    "name": "Splinter", "typeLine": "Sorcery", "manaCost": "{2}{R}", "power": None, "toughness": None,
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   _target("targetCreature", CREATURES, 1, 1), _target("otherCreatures", CREATURES, 0, 2)]},
               "effects": [
                   {"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}, "source": SELF,
                    "recipient": {"kind": "chosenTarget", "id": "targetCreature"}},
                   {"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                    "recipient": {"kind": "chosenTargets", "id": "otherCreatures"}}]}],
}


def _aimed(main: str, extras: tuple[str, ...]) -> dict[str, Any]:
    shown = {"targetCreature": {"instanceId": main}, **({"otherCreatures": {"instanceId": extras[0]}} if extras else {})}
    return {"castSourceZone": "hand", "__deepdeckTargetBattlefieldIdentitiesV1": shown,
            "targetCreature": [{"permanent": {"instanceId": main}}],
            **({"otherCreatures": [{"permanent": {"instanceId": i}} for i in extras]} if extras else {})}


def test_a_spell_aimed_at_one_card_takes_it_in_its_own_slot_and_no_other_target() -> None:
    net = build_petri_net([SPLINTER, MOUNTAIN], [BEAR, OX, ELK])
    tid = "cast:me:Splinter@Bear#aimed"
    _with(net, _move(tid, "cast", "Splinter", target="Bear", targetId="targetCreature", effect="dealDamage",
                     copiesForEach="Mirror", inputs=[("hand:me:Splinter", const(1))],
                     reads=[("bf:opponent:Bear", const(1))]))
    options = [{"id": f"cast:s1:{k}", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast Splinter",
                "decisions": _aimed(main, extras)}
               for k, (main, extras) in enumerate([("b1", ()), ("b1", ("o1", "e1")), ("o1", ("b1",))])]
    theirs = [_instance("b1", BEAR, THEM), _instance("o1", OX, THEM), _instance("e1", ELK, THEM)]
    decision = _decision("priority", options, _game(hand=[_instance("s1", SPLINTER)], theirs=theirs))
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision, net, Step(tid))] == ["cast:s1:0"]
    # without the copy trigger the plan reads, the option with the fewest other targets
    net.transitions[tid].provenance.pop("copiesForEach")
    assert [a.id for a in agent._matching(decision, net, Step(tid))] == ["cast:s1:0"]
    # and with a copy trigger, no option that names another target fits
    net.transitions[tid].provenance["copiesForEach"] = "Mirror"
    narrowed = _decision("priority", options[1:], decision.game.raw)
    assert agent._matching(narrowed, net, Step(tid)) == []


# -- the player each mode of a modal spell is aimed at ------------------------------------------------------


RALLY = {  # choose one or both: creatures target player controls gain trample; 2 damage to target creature
    "name": "Rally", "typeLine": "Instant", "manaCost": "{1}{R}", "power": None, "toughness": None,
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseModes", "id": "chosenModes", "minimum": 1, "maximum": {"kind": "integer", "value": 2},
                    "options": ["mode1", "mode2"], "allowRepeated": False},
                   {**_target("mode1:possessorTargetPlayer", {"kind": "players"}, 1, 1),
                    "condition": {"kind": "selectionContains", "value": "mode1",
                                  "selection": {"kind": "decisionResult", "decisionId": "chosenModes"}}},
                   {**_target("mode2:targetPermanent", CREATURES, 1, 1),
                    "condition": {"kind": "selectionContains", "value": "mode2",
                                  "selection": {"kind": "decisionResult", "decisionId": "chosenModes"}}}]},
               "effects": [
                   {"kind": "conditional", "condition": {"kind": "selectionContains", "value": "mode1",
                                                         "selection": {"kind": "decisionResult",
                                                                       "decisionId": "chosenModes"}},
                    "then": [{"kind": "grantKeyword", "keyword": "trample",
                              "duration": {"kind": "untilEndOfCurrentTurn"},
                              "object": {"kind": "eachPermanent", "where": {"kind": "cardTypeContains",
                                                                            "value": "Creature"},
                                         "player": {"kind": "chosenTarget", "id": "mode1:possessorTargetPlayer"}}}]},
                   {"kind": "conditional", "condition": {"kind": "selectionContains", "value": "mode2",
                                                         "selection": {"kind": "decisionResult",
                                                                       "decisionId": "chosenModes"}},
                    "then": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 2}, "source": SELF,
                              "recipient": {"kind": "chosenTarget", "id": "mode2:targetPermanent"}}]}]}],
}


def test_a_mode_aimed_at_a_player_maps_to_the_option_naming_that_player() -> None:
    net = build_petri_net([RALLY, WURM, MOUNTAIN], [BEAR])
    mode1 = [t for t in net.transitions.values() if t.kind == "cast" and t.provenance.get("mode") == "mode1"]
    assert mode1 and all(t.provenance.get("modePlayers") == {"mode1": "me"} for t in mode1)
    options = [{"id": f"cast:r1:{k}", "kind": "castSpell", "cardInstanceId": "r1", "label": "Cast Rally: mode1",
                "decisions": {"castSourceZone": "hand", "chosenModes": ["mode1"],
                              "mode1:possessorTargetPlayer": [{"player": {"playerId": player}}]}}
               for k, player in enumerate((THEM, ME))]
    decision = _decision("priority", options, _game(hand=[_instance("r1", RALLY)], battlefield=[_instance("w1", WURM)]))
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision, net, Step(mode1[0].id))] == ["cast:r1:1"]


# -- no line: the opponent's stack, and a move the net cannot map ------------------------------------------


BOLT = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "power": None, "toughness": None, "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [_target("target", {"kind": "anyTarget"}, 1, 1)]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}


def test_with_the_opponents_spell_on_the_stack_an_answer_the_expectimax_values_is_played() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=2000, pns_ms=2000, expectimax_ms=2000)
    agent.use_deck([{**BOLT, "quantity": 1}, {**MOUNTAIN, "quantity": 1}])
    options: list[dict[str, Any]] = [{"id": "bolt", "kind": "castSpell", "cardInstanceId": "x1", "label": "Cast Bolt",
                "decisions": {"castSourceZone": "hand", "target": {"player": {"playerId": THEM}}}},
               {"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    game = _game(hand=[_instance("x1", BOLT)], battlefield=[_instance("m1", MOUNTAIN)], their_life=3,
                 stack=[{"id": "s1", "kind": "spell", "controller": THEM, "sourceCardId": "t1"}])
    response = asyncio.run(agent.make_decision(_decision("priority", options, game)))
    assert response.action_id == "bolt" and stub.calls == 1
    assert agent.counters["stack.answer"] == 1 and agent.counters["stack.theirs"] == 0


def test_an_unmapped_move_that_spends_mana_is_not_played_when_no_move_gains_anything() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=2000, pns_ms=2000, expectimax_ms=2000)
    agent.use_deck([{**WURM, "quantity": 1}])
    paid = [{"sourceId": "m1", "mana": ["R"]}]
    options: list[dict[str, Any]] = [{"id": "act", "kind": "activateAbility", "cardInstanceId": "w1", "label": "Activate Wurm ({1})",
                "decisions": {"abilityRuleIndex": 0, "manaPayment": paid}},
               {"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    game = _game(battlefield=[_instance("w1", WURM)], theirs=[_instance("b1", BEAR, THEM)], their_life=5)
    response = asyncio.run(agent.make_decision(_decision("priority", options, game)))
    assert stub.calls == 1 and response.action_id == "pass"
    assert agent.counters["veto.wasteful"] == 1
    assert (agent.last_decision_explanation or {})["netPlan"]["wasteful"] is True  # type: ignore[index]
