"""Mana the Engine does not pay with by itself (a Spirit Guide exiled from the hand) is made first, then the spell is cast."""

from __future__ import annotations

import asyncio
import copy
import threading
from dataclasses import replace
from typing import Any

import pytest
from deepdeck_agent import Decision
from test_net_adversary import BOLT, ME, MOUNTAIN, THEM, Stub
from test_net_stack import SELF as YOU
from test_net_stack import loses, trigger
from test_net_tree import net_ready, tree_agent
from test_net_value import PASS, facing_the_wurm

from deepdeck_examples import net_value
from deepdeck_examples.effect_graph.petri_builder import build_petri_net
from deepdeck_examples.effect_graph.petri_net import const
from deepdeck_examples.effect_graph.win_share import OutOfTime
from deepdeck_examples.net_tree import _sources, pays

SELF = {"kind": "self"}
GUIDE = {"name": "Guide", "typeLine": "Creature — Ape Spirit", "manaCost": "{2}{R}", "power": "2", "toughness": "2", "rules": [{
    "activationZone": "hand", "kind": "manaAbility", "source": SELF,
    "costs": [{"kind": "exileSource", "object": SELF, "zone": "hand"}],
    "effects": [{"kind": "addMana", "mana": "{R}", "player": {"kind": "controllerOf", "object": SELF}}]}]}
BLAST = {**BOLT, "name": "Blast", "typeLine": "Sorcery", "manaCost": "{1}{R}"}
EXILE = {"id": "exile", "kind": "activateAbility", "cardInstanceId": "g1", "label": "Activate Guide from hand",
         "decisions": {"abilityRuleIndex": 0, "activationSourceZone": "hand", "offBattlefieldActivation": True,
                       "offBattlefieldManaProduced": ["R"], "manaPayment": []}}
TAP = {"id": "tap-m1", "kind": "activateAbility", "cardInstanceId": "m1", "label": "Tap Mountain: Add {R}",
       "decisions": {"abilityRuleIndex": 0, "manaAbility": True, "manaProduced": ["R"]}}
CAST = {"id": "cast", "kind": "castSpell", "cardInstanceId": "h1", "label": "Cast Blast from hand"}


class Engine:
    """It pays with permanents and with the mana that floats, never with a card of the hand."""

    def __init__(self, *, floating: bool, refuses: bool = False, why: str = "noLegalAction") -> None:
        self.why = why
        self.offers = {"g1": EXILE, "m1": TAP} | ({"h1": CAST} if floating and not refuses else {})
        self.asked: list[str] = []

    async def __call__(self, proposal: dict[str, Any]) -> dict[str, Any]:
        card = proposal["cardInstanceId"]
        self.asked.append(card)
        offered = self.offers.get(card)
        return {"id": "x", "kind": "priority", "optionsDeferred": True, "options": [PASS, *([offered] if offered else [])],
                **({"openedCardInstanceId": card} if offered else {"refusal": self.why})}


def position(engine: Engine | None, *, floating: bool) -> Decision:
    """The opponent at 3 life: one Mountain, a Blast of 3 for two mana and a Guide (or the red mana it made)."""
    asked = facing_the_wurm(resolved=False)
    raw = copy.deepcopy(asked.game.raw)
    me = raw["players"][0]
    raw["players"][1]["life"] = 3
    me["hand"] = [{"instanceId": "h1", "definition": {**BLAST}}]
    if floating:
        me["manaPool"] = [{"symbol": "R"}]
        me["exile"] = [{"instanceId": "g1", "definition": {**GUIDE}}]
    else:
        me["hand"].append({"instanceId": "g1", "definition": {**GUIDE}})
    options = [PASS] if engine is not None else [PASS, TAP, *([CAST] if floating else [EXILE])]
    asked_raw = {"id": "x", "kind": "priority", "playerId": ME, "options": options, "optionsDeferred": engine is not None}
    return Decision("x", ME, asked_raw, type(asked.game)(raw, ME), engine)


@pytest.mark.parametrize("submits", [True, False])
def test_the_guide_is_exiled_then_the_spell_is_cast(submits: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    first = Engine(floating=False) if submits else None
    assert asyncio.run(agent.make_decision(position(first, floating=False))).action_id == "exile"
    if first is not None:
        assert first.asked[0] == "h1" and first.asked[-1] == "g1"  # the spell first: the Engine may pay for it by itself
    # the mana floats: the rest of the same move is played, and nothing is searched again
    assert agent._plan is not None
    monkeypatch.setattr(agent, "_weigh", lambda *a, **k: pytest.fail("searched"))
    then = Engine(floating=True) if submits else None
    assert asyncio.run(agent.make_decision(position(then, floating=True))).action_id == "cast"
    assert then is None or then.asked == ["h1"]


@pytest.mark.parametrize("submits", [True, False])
@pytest.mark.parametrize("late", ["net", "plan"])
def test_what_the_guide_was_exiled_for_is_cast_on_a_slow_machine(late: str, submits: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole net arrives between the two decisions, or no time was left to keep the plan: nothing is thought again."""
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    here = threading.Event()
    ask = agent.ahead.ask
    if late == "net":
        monkeypatch.setattr(agent.ahead, "ask", lambda name, make, *rest: ask(name, lambda: (here.wait(60), make())[1], *rest))
    else:
        def cut(*args: Any, **more: Any) -> Any:
            raise OutOfTime
        monkeypatch.setattr(net_value, "make_plan", cut)
    first = position(Engine(floating=False) if submits else None, floating=False)
    assert asyncio.run(agent.make_decision(first)).action_id == "exile"
    here.set()
    net_ready(agent, first)
    assert (agent.value_counters["net.stale"] > 0) is (late == "net") and (agent._plan is None) is (late == "plan")
    monkeypatch.setattr(agent, "_weigh", lambda *a, **k: pytest.fail("searched"))
    then = position(Engine(floating=True) if submits else None, floating=True)
    assert asyncio.run(agent.make_decision(then)).action_id == "cast"
    assert agent.value_counters["mana.used"] == 1


def test_the_mana_made_is_weighed_again_once_something_else_happened() -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    assert asyncio.run(agent.make_decision(position(None, floating=False))).action_id == "exile"
    then = position(None, floating=True)
    then.game.raw["step"] = "postcombatMain"
    asyncio.run(agent.make_decision(then))
    assert agent.value_counters["mana.used"] == 0


def test_a_guide_exiled_in_answer_to_the_stack_pays_for_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """No plan is kept while the stack waits."""
    agent = tree_agent(Stub(), {**BLAST, "typeLine": "Instant"}, GUIDE, MOUNTAIN)

    def answering(floating: bool) -> Decision:
        asked = position(None, floating=floating)
        asked.game.raw["players"][0]["hand"][0]["definition"]["typeLine"] = "Instant"
        asked.game.raw["players"][0]["life"] = 3
        asked.game.raw["stack"] = trigger(THEM, loses(4, {"kind": "opponentsOf", "player": YOU}))  # (dead once it resolves)
        return asked

    net_ready(agent, answering(False))
    assert asyncio.run(agent.make_decision(answering(False))).action_id == "exile"
    assert agent._plan is None
    monkeypatch.setattr(agent, "_explore", lambda *a, **k: pytest.fail("searched"))
    assert asyncio.run(agent.make_decision(answering(True))).action_id == "cast"


def test_a_move_the_engine_refuses_is_told_with_its_reason() -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    engine = Engine(floating=True, refuses=True)
    assert asyncio.run(agent.make_decision(position(engine, floating=True))).action_id == "pass"
    told: Any = agent.last_decision_explanation
    assert [m["why"] for m in told["netPlan"]["notOffered"]][:1] == ["noLegalAction"]
    assert "g1" not in engine.asked  # no card of the hand is given up for a move that does not plan it


@pytest.mark.parametrize("why", ["illegalTargets", "illegalModes", "illegalChoice"])
def test_no_card_is_given_up_for_a_spell_that_does_not_lack_mana(why: str) -> None:
    agent = tree_agent(Stub(), BLAST, GUIDE, MOUNTAIN)
    engine = Engine(floating=False, why=why)
    assert asyncio.run(agent.make_decision(position(engine, floating=False))).action_id == "pass"
    assert "h1" in engine.asked


@pytest.mark.parametrize("submits", [True, False])
def test_no_card_is_given_up_when_the_engine_makes_less_mana_than_planned(submits: bool) -> None:
    """A land that makes less than the net reads (City of Traitors under Magus of the Moon): the spell stays unpaid."""
    player = {"kind": "controllerOf", "object": SELF}
    city = {"name": "City", "typeLine": "Land", "manaCost": "", "rules": [{
        "kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
        "effects": [{"kind": "addMana", "mana": "{C}{C}", "player": player}]}]}
    blast = {**BLAST, "manaCost": "{2}{R}"}

    def played(made: list[str], *others: str) -> str:
        """`others`: permanents that make {R} in the Engine, and nothing in the net."""
        agent = tree_agent(Stub(), blast, GUIDE, city)
        plain = {"name": "Plain", "typeLine": "Artifact", "manaCost": "", "rules": []}
        taps = {i: {**TAP, "id": f"tap-{i}", "cardInstanceId": i} for i in others}
        tap = {**TAP, "label": "Tap City", "decisions": {"abilityRuleIndex": 0, "manaAbility": True, "manaProduced": made}}
        engine = Engine(floating=False)
        engine.offers |= {"m1": tap, **taps}
        asked = position(engine if submits else None, floating=False)
        me = asked.game.raw["players"][0]
        me["hand"][0]["definition"] = blast
        me["battlefield"] = [{"instanceId": i, "controller": ME, "definition": city if i == "m1" else plain} for i in ("m1", *others)]
        asked.raw["options"] += taps.values()
        asked.raw["options"] = [tap if o["id"] == TAP["id"] else o for o in asked.raw["options"]]
        done = str(asyncio.run(agent.make_decision(asked)).action_id)
        assert engine.asked.count("m1") <= 1  # (the Engine counts the rounds)
        return done

    assert played(["C", "C"]) == "exile"
    assert played(["R"]) == "pass"
    assert played(["R"], "x1") == "exile"  # (the mana the net did not read pays all the same)


@pytest.mark.parametrize(("cost", "generic", "made", "paid"), [
    ({"R": 1}, 2, [["CC"], ["R"]], True),
    ({"R": 1}, 2, [["R"], ["R"]], False),  # (the first land makes one mana only)
    ({"R": 1}, 2, [["R"], ["W", "U"], ["R"]], True),
    ({"R": 1, "G": 1}, 0, [["R", "G"], ["R"]], True),
    ({"R": 1, "G": 1}, 0, [["R", "G"], ["U"]], False),
    ({"U": 1}, 2, [["WWW", "UUU"]], True),
    ({}, 0, [], True),
])
def test_what_pays_for_a_cost(cost: dict[str, int], generic: int, made: list[list[str]], paid: bool) -> None:
    assert pays(cost, generic, [[(symbols, {}, 0) for symbols in source] for source in made]) is paid


def test_what_a_source_costs_is_owed_too() -> None:
    star = [("U", {}, 1), ("R", {}, 1)]  # ({1}: one mana of any colour)
    red = [("R", {}, 0)]
    assert pays({"U": 1}, 0, [star, red]) and pays({"U": 1}, 0, [red, star])
    assert not pays({"U": 1}, 0, [star]) and not pays({"U": 1}, 1, [star, red]) and not pays({"U": 1}, 0, [star, star])


def test_two_copies_are_exiled_one_after_the_other_and_another_source_may_pay() -> None:
    """{3}{R} with two Guides, a Mountain and a land that makes less than the net reads: four mana all the same."""
    blast = {**BLAST, "manaCost": "{3}{R}"}
    agent = tree_agent(Stub(), blast, GUIDE, GUIDE, MOUNTAIN)
    asked = position(None, floating=False)
    me = asked.game.raw["players"][0]
    me["hand"] = [{"instanceId": "h1", "definition": blast}, *({"instanceId": g, "definition": GUIDE} for g in ("g1", "g2"))]
    me["battlefield"].append({"instanceId": "m2", "controller": ME, "definition": {**MOUNTAIN}})
    tap = {**TAP, "id": "tap-m2", "cardInstanceId": "m2"}
    asked.raw["options"] = [PASS, TAP, tap, EXILE, {**EXILE, "id": "exile-2", "cardInstanceId": "g2"}]
    assert str(asyncio.run(agent.make_decision(asked)).action_id).startswith("exile")
    asked.raw["options"].remove(tap)
    assert asyncio.run(tree_agent(Stub(), blast, GUIDE, GUIDE, MOUNTAIN).make_decision(asked)).action_id == "pass"


def test_a_source_that_costs_mana_the_engine_does_not_offer_yet_counts() -> None:
    """{U} with a Guide and an artifact that turns {1} into one mana of any colour: offered once the red mana floats."""
    star = {"name": "Star", "typeLine": "Artifact", "manaCost": "{1}", "rules": [{
        "kind": "manaAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{1}"}, {"kind": "sacrificePermanent", "permanent": SELF}],
        "effects": [{"kind": "addMana", "mana": "{U}", "player": {"kind": "controllerOf", "object": SELF}}]}]}
    blast = {**BLAST, "manaCost": "{U}"}
    asked = position(None, floating=False)
    me = asked.game.raw["players"][0]
    me["hand"][0]["definition"], me["battlefield"] = blast, [{"instanceId": "s1", "controller": ME, "definition": star}]
    asked.raw["options"] = [PASS, EXILE]
    assert asyncio.run(tree_agent(Stub(), blast, GUIDE, star, MOUNTAIN).make_decision(asked)).action_id == "exile"


def test_the_copy_an_effect_lets_me_play_is_the_one_asked_for() -> None:
    """Three copies in exile, one of them exiled for me to play this turn."""
    net = build_petri_net([BLAST, MOUNTAIN], [MOUNTAIN])
    asked = position(None, floating=True)
    raw = asked.game.raw
    raw["players"][0]["exile"] = [{"instanceId": i, "definition": {**BLAST}} for i in ("e1", "e2", "e3")]
    raw["players"][0]["hand"] = []
    raw["permissions"] = [{"cardInstanceId": "e2", "action": "play", "normalCostsApply": True, "expiresAfterTurn": 3}]
    cast = replace(net.transitions["cast:me:Blast"], inputs=[("playable:me:Blast", const(1))])
    assert [c.id for c in _sources(asked, net, cast)] == ["e2", "e1"]


def test_a_land_that_counts_its_uses_is_tapped_before_the_spell() -> None:
    """Eumidian Hatchery: "{T}, Pay 1 life: Add {B}. Put a hatchling counter on this land." The Engine does not pay with it."""
    player = {"kind": "controllerOf", "object": SELF}
    one = {"kind": "integer", "value": 1}
    hatchery = {"name": "Hatchery", "typeLine": "Land", "manaCost": "", "rules": [{
        "kind": "manaAbility", "source": SELF,
        "costs": [{"kind": "tap", "object": SELF}, {"kind": "payLife", "player": player, "amount": one}],
        "effects": [{"kind": "addMana", "mana": "{R}", "player": player},
                    {"kind": "putCounters", "counter": "hatchling", "count": one, "permanent": SELF}]}]}
    tap = {"id": "tap", "kind": "activateAbility", "cardInstanceId": "g1", "label": "Tap Hatchery: Pay 1 life, add {R}",
           "decisions": {"abilityRuleIndex": 0, "manaAbility": True, "manaProduced": ["R"]}}
    agent = tree_agent(Stub(), BLAST, hatchery, MOUNTAIN)
    engine = Engine(floating=False)
    engine.offers = {"g1": tap, "m1": TAP}
    asked = position(engine, floating=False)
    me = asked.game.raw["players"][0]
    me["hand"].pop()
    me["battlefield"].append({"instanceId": "g1", "controller": ME, "definition": {**hatchery}})
    assert asyncio.run(agent.make_decision(asked)).action_id == "tap"
    assert engine.asked[0] == "h1" and engine.asked[-1] == "g1"


def test_a_card_exiled_for_its_own_ability_is_not_in_the_graveyard() -> None:
    net = build_petri_net([GUIDE, MOUNTAIN], [MOUNTAIN])
    made = {p for p, _ in net.transitions["mana:me:Guide:0"].outputs}
    assert made == {"exile:me", "mana:me", "mana:me:R"}


def test_a_cast_paid_with_a_card_of_the_hand_is_found_when_its_enter_trigger_is_stopped() -> None:
    """An evoke under a Torpor Orb: the net's cast without the trigger names the card it exiles like the other."""
    enters = {"kind": "enterBattlefield", "object": SELF}
    evoked = {"name": "Evoked", "typeLine": "Creature", "manaCost": "{3}{R}{R}", "power": "3", "toughness": "3", "rules": [
        {"kind": "triggeredAbility", "source": SELF, "event": enters, "effects": [
            {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": {"kind": "controllerOf", "object": SELF}}]},
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "alternativeCost", "mode": "evoke", "costs": [
            {"kind": "exileCard", "zone": {"kind": "hand", "player": {"kind": "controllerOf", "object": SELF}}}]}}]}
    orb = {"name": "Orb", "typeLine": "Artifact", "manaCost": "{2}", "rules": [{
        "kind": "staticAbility", "source": SELF, "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
        "modifiers": [{"kind": "suppressTriggerCreation", "causedBy": {"kind": "enterBattlefield", "object": {
            "kind": "eventObject", "where": {"kind": "cardTypeContains", "value": "Creature"}}}}]}]}
    net = build_petri_net([evoked, BLAST], [MOUNTAIN, orb])
    casts = {t.id: t.provenance.get("pitches") for t in net.transitions.values() if t.id.startswith("cast:me:Evoked@alt0~exiling:Blast")}
    assert any(i.endswith("~quiet") for i in casts) and set(casts.values()) == {"Blast"}
