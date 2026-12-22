""""Target creature can't block this turn" as a trigger resolves: the follower gives the trigger the
creature the plan chose, and the position read back from the Engine shows that creature out of the
blocks, as the net predicted (synthetic cards)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from deepdeck_agent import Decision
from test_net_adversary_follower_plan_gaps import (
    BEAR,
    ME,
    MOUNTAIN,
    OX,
    SELF,
    THEM,
    WURM,
    Stub,
    _card,
    _creature,
    _decision,
    _game,
    _instance,
    _with,
)

from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import (
    Transition,
    build_petri_net,
    const,
    marking_from_decision,
)
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _trigger_aims

CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
CANT_BLOCK = {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "cantBlock"}}


def _enters(keyword: str) -> dict[str, Any]:
    """"When this enters, target creature gains `keyword` until end of turn"."""
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
            "declaration": {"kind": "castingDeclaration", "decisions": [
                {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "permanents", "where": CREATURE}}]},
            "effects": [{"kind": "grantKeyword", "keyword": keyword, "duration": {"kind": "untilEndOfCurrentTurn"},
                         "object": {"kind": "chosenTarget", "id": "targetPermanent"}}]}


GRIP = _card("Grip", "Enchantment — Aura", "{1}", rules=[
    {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
    _enters("cantBlock"),
    {"kind": "staticAbility", "source": SELF, "activeWhile": {
        "kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}, "modifiers": [
        {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
         "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]}])
HERALD = {**_creature("Herald"), "rules": [_enters("cantBlock")]}
MENTOR = {**_creature("Mentor"), "rules": [_enters("flying")]}
THEIRS = [_instance("b1", OX, THEM), _instance("b2", BEAR, THEM)]


def _asked(source: dict[str, Any], ids: tuple[str, ...], mine: list[dict[str, Any]]) -> Decision:
    """The Engine asks for the trigger's target: one option per creature, in the order of `ids`."""
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "s1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ids]
    return _decision("resolutionChoice", options, _game(battlefield=[*mine, source], theirs=THEIRS), sourceCard=source)


@pytest.mark.parametrize(("spell", "move", "cast", "target"), [
    (GRIP, "cast:me:Grip+cantBlock@Bear@Wurm", "cast-w1", "target-b2"),  # an Aura on my creature
    (HERALD, "cast:me:Herald+cantBlock@Bear", "cast", "target-b2"),  # the cast names no target
    (MENTOR, "cast:me:Mentor+flying@Wurm", "cast", "target-w1"),  # a keyword for a creature of mine
])
def test_an_enter_trigger_that_grants_a_keyword_goes_to_the_planned_creature(
        spell: dict[str, Any], move: str, cast: str, target: str) -> None:
    net = build_petri_net([spell, WURM, MOUNTAIN], [BEAR, OX])
    assert move in net.transitions
    in_hand, wurm, elk = _instance("s1", spell), _instance("w1", WURM), _instance("e1", _creature("Elk"))
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast",
                "decisions": {"castSourceZone": "hand", "targetPermanent": [{"instanceId": i}]}}
               for i in ("b1", "b2", "w1")] if spell is GRIP else \
        [{"id": "cast", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast",
          "decisions": {"castSourceZone": "hand"}}]
    agent = AdversarialPlannerAgent(Stub())
    decision = _decision("priority", options, _game(hand=[in_hand], battlefield=[elk, wurm], theirs=THEIRS))
    assert [a.id for a in agent._matching(decision, net, Step(move))] == [cast]
    response = asyncio.run(agent.make_decision(_asked(in_hand, ("e1", "b1", "w1", "b2"), [elk, wurm])))
    assert response.action_id == target and agent.counters["planned.target"] == 1


def test_a_trigger_of_the_line_that_grants_a_keyword_names_its_target() -> None:
    # "whenever this attacks, target creature can't block this turn": a step of its own in the plan
    net = build_petri_net([WURM, MOUNTAIN], [BEAR, OX])
    _with(net, Transition("trigger:me:Wurm+cantBlock@Bear", "trigger", "me", "Wurm", "Bear can't block",
                          inputs=[("bf:opponent:Bear", const(1))], outputs=[("tapped:opponent:Bear", const(1))],
                          provenance={"card": "Wurm", "grant": "cantBlock", "kind": "Bear"}))
    plan = [Step("attack:me:Wurm"), Step("trigger:me:Wurm+cantBlock@Bear"), Step("pass:me:declareAttackers")]
    assert [(card, theirs) for _, card, theirs, _ in _trigger_aims(net, plan, plan[0])] == [("Bear", True)]


def test_a_creature_that_cant_block_this_turn_is_read_where_the_net_puts_it() -> None:
    net = build_petri_net([HERALD, WURM, MOUNTAIN], [BEAR, OX])

    def seen(until: int | None, active: int = 0, holder: str = THEM) -> dict[str, float]:
        rule = CANT_BLOCK if until is None else {**CANT_BLOCK, "temporaryUntilTurn": until}
        barred = _instance("x1", {**(BEAR if holder == THEM else WURM), "rules": [rule]}, holder)
        game = _game(battlefield=[barred] if holder == ME else [], theirs=[barred] if holder == THEM else [])
        return marking_from_decision(net, {"playerId": ME, "observation": {**game, "activePlayer": active}})

    # the net's own move takes the Bear out of the blocks as a tapped creature: so does the reader
    t = net.transitions["cast:me:Herald+cantBlock@Bear"]
    assert ("tapped:opponent:Bear", 1) in [(p, w.constant()) for p, w in t.outputs]
    now = seen(3)
    assert now.get("tapped:opponent:Bear") == 1 and not now.get("bf:opponent:Bear")
    assert view(net, now)["tapped:opponent:Bear"] == 1
    # over (an earlier turn's), on its own turn, or on my own attacker: nothing to keep out
    assert seen(2).get("bf:opponent:Bear") == 1
    assert seen(3, active=1).get("bf:opponent:Bear") == 1
    assert seen(3, holder=ME).get("bf:me:Wurm") == 1
