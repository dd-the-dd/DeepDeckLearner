"""A card name chosen (`petri_build_names.py`, `net_naming.py`): what it does in the net, and which one v5 takes."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from test_net_adversary import BEAR, ME, MOUNTAIN, THEM, WURM, Stub
from test_net_tree import net_ready, tree_agent
from test_net_value import PASS, facing_the_wurm

from deepdeck_examples import net_tree
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_marking import marking_from_decision
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_naming import what_it_does

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CHOSEN = {"kind": "nameEquals", "value": {"kind": "storedDecision", "object": SELF, "decisionId": "chosenCardName"}}
TARGET = {"kind": "chosenTarget", "id": "targetPlayer"}
TAP = {"kind": "tap", "object": SELF}


def card(instance: str, definition: dict[str, Any], controller: str) -> dict[str, Any]:
    return {"instanceId": instance, "controller": controller, "owner": controller, "tapped": False, "definition": definition}


def static(modifier: Mapping[str, Any]) -> dict[str, Any]:
    return {"kind": "staticAbility", "source": SELF, "modifiers": [modifier], "activeWhile": {
        "kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}}


def entering(kind: str, decision: str) -> dict[str, Any]:
    return {"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
            "decisions": [{"kind": kind, "id": decision, "where": None}],
            "replacement": [{"kind": "storeDecision", "decisionId": decision}]}


# as it enters, choose a card name; its spells cost {3} more, its abilities but mana abilities can't be activated
SEAL: dict[str, Any] = {"name": "Seal", "typeLine": "Artifact", "manaCost": "{1}", "rules": [
    entering("chooseCardName", "chosenCardName"),
    static({"kind": "additionalCastingCost", "cost": {"kind": "payMana", "manaCost": "{3}"},
            "players": {"kind": "eachPlayer"}, "where": CHOSEN}),
    static({"kind": "prohibitActivation", "abilities": {"kind": "activatedAbilities", "sourceWhere": CHOSEN, "where": {
        "kind": "not", "operand": {"kind": "isManaAbility"}}}})]}
# {T}: 5 damage to any target; {T}: add {C}
CANNON: dict[str, Any] = {"name": "Cannon", "typeLine": "Artifact", "manaCost": "{2}", "rules": [
    {"kind": "activatedAbility", "source": SELF, "costs": [TAP], "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]}, "effects": [
            {"kind": "dealDamage", "amount": {"kind": "integer", "value": 5}, "recipient": {"kind": "chosenTarget", "id": "target"},
             "source": SELF}]},
    {"kind": "manaAbility", "source": SELF, "costs": [TAP], "effects": [
        {"kind": "addMana", "mana": "{C}", "player": YOU}]}]}
ANCIENT: dict[str, Any] = {"name": "Ancient Ruin", "typeLine": "Land", "manaCost": "", "rules": [CANNON["rules"][1]]}
WHISPER: dict[str, Any] = {"name": "Whisper", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
    "kind": "spellAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {"kind": "players"}}]},
    "effects": [
        {"kind": "chooseCardName", "id": "resolutionCardName", "player": YOU, "where": None},
        {"kind": "discardCards", "player": TARGET, "cards": {
            "kind": "cardsInZone", "zone": {"kind": "hand", "player": TARGET},
            "where": {"kind": "chosenCardName", "decisionId": "resolutionCardName"}}}]}]}
PLAGUE: dict[str, Any] = {"name": "Plague", "typeLine": "Creature — Carrier", "manaCost": "{2}{B}", "power": "2", "toughness": "2",
                          "rules": [entering("chooseCreatureType", "chosenCreatureType"), static({
                              "kind": "modifyPowerToughness", "power": {"kind": "integer", "value": -1},
                              "toughness": {"kind": "integer", "value": -1}, "objects": {
                                  "kind": "permanents", "controller": {"kind": "opponentsOf", "player": YOU},
                                  "where": {"kind": "chosenCreatureType", "decisionId": "chosenCreatureType"}}})]}


def _instant(name: str, cost: str, damage: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "loseLife", "amount": {"kind": "integer", "value": damage}, "player": {"kind": "opponentsOf", "player": YOU}}]}]}


SHOCK, GROWTH = _instant("Shock", "{R}{R}", 4), _instant("Growth", "{G}{G}", 1)


def built() -> Any:
    return build_petri_net([SEAL, CANNON, MOUNTAIN] * 7, [CANNON, BEAR, MOUNTAIN] * 7)


def test_a_chosen_name_blocks_that_name_alone_on_both_sides_and_spares_mana() -> None:
    net = built()
    place = "named:me:Seal:Cannon"
    guarded = {t.id: t for t in net.transitions.values() if any(g.place.startswith("named:") for g in t.guards)}
    assert guarded and {t.card for t in guarded.values()} == {"Cannon"} and {t.side for t in guarded.values()} == {"me", "opponent"}
    assert all(t.kind == "activate" for t in guarded.values())
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:opponent:Cannon": 1, "perms:opponent": 1})
    fires = [t for t in guarded.values() if t.side == "opponent"]
    mana = [t for t in net.transitions.values() if t.kind == "mana" and t.side == "opponent" and t.card == "Cannon"]
    assert any(net.enabled(marking, t) for t in fires) and any(net.enabled(marking, t) for t in mana)
    assert not any(net.enabled({**marking, place: 1.0}, t) for t in fires)
    assert any(net.enabled({**marking, place: 1.0}, t) for t in mana)
    assert any(net.enabled({**marking, "named:me:Seal:Bear": 1.0}, t) for t in fires)


def test_a_chosen_name_taxes_that_name_alone() -> None:
    net = built()
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"hand:opponent:Bear": 1, "hand:opponent": 1, "mana:opponent": 3, "mana:opponent:G": 3})
    bear = net.transitions["cast:opponent:Bear"]
    assert net.enabled(marking, bear) and net.enabled({**marking, "named:me:Seal:Cannon": 1.0}, bear)
    assert not net.enabled({**marking, "named:me:Seal:Bear": 1.0}, bear)
    assert net.enabled({**marking, "named:me:Seal:Bear": 1.0, "mana:opponent": 4, "mana:opponent:G": 4}, bear)


def test_the_entering_move_is_listed_once_and_made_with_a_name_when_asked() -> None:
    net = built()
    assert not any("#naming:" in t for t in net.transitions)
    named = net.transitions["cast:me:Seal#naming:Cannon"]
    marking = {**initial_marking(net, active="me", step="main1"), "hand:me:Seal": 1.0, "hand:me": 1.0,
               "mana:me": 1.0, "mana:me:R": 1.0}
    assert net.settle(net.fire(marking, named)).get("named:me:Seal:Cannon") == 1
    assert not net.settle(net.fire(marking, net.transitions["cast:me:Seal"])).get("named:me:Seal:Cannon")
    assert "cast:me:Seal#naming:Mountain" not in net.transitions  # (nothing of it to stop)


@pytest.mark.parametrize("told", ["rules", "card", "event"])
def test_the_name_a_permanent_chose_is_read_from_the_game(told: str) -> None:
    rule = {"kind": "storedDecisionValue", "decisionId": "chosenCardName", "value": "Cannon"}
    seal = {**card("s1", SEAL, ME), "definition": {**SEAL, "rules": [*SEAL["rules"], *([rule] if told == "rules" else [])]}}
    if told == "card":
        seal["chosenValues"] = [{"decisionId": "chosenCardName", "value": "Cannon"}]
    raw = facing_the_wurm(resolved=False).game.raw
    raw["players"][0]["battlefield"].append(seal)
    raw["events"] = [{"kind": "cardNameChosen", "cardInstanceId": "s1", "detail": {"name": "Cannon"}}] if told == "event" else []
    marking = marking_from_decision(built(), {"playerId": ME, "observation": raw})
    assert {p: v for p, v in marking.items() if p.startswith("named:") and v} == {"named:me:Seal:Cannon": 1}


def choice(source: dict[str, Any], kind: str, decision_id: str, names: list[str], **zones: Any) -> Any:
    asked = facing_the_wurm(resolved=False)
    me, them = asked.game.raw["players"]
    them["battlefield"], me["hand"] = zones.get("theirs", []), []
    options = [{"id": f"o{i}", "kind": "chooseResolution", "label": f"Choose {n}", "decisions": {decision_id: [n]}}
               for i, n in enumerate(names)]
    raw = {"id": "r", "kind": kind, "playerId": ME, "options": options, "sourceCard": {"instanceId": "s1", "definition": source},
           "choice": {"kind": "cardNameSelection", "decisionId": decision_id, "suggestions": names}}
    return type(asked)("r", ME, raw, asked.game)


def test_the_name_chosen_is_the_one_that_does_the_most_for_its_player() -> None:
    # at 4 life under a Cannon that takes 5 each turn; the first name offered is a land of mine that makes mana
    names = ["Ancient Ruin", "Bear", "Cannon", "Seal"]
    asked = choice(SEAL, "replacementChoice", "chosenCardName", names, theirs=[card("c1", CANNON, THEM)])
    agent = tree_agent(Stub(), SEAL, ANCIENT, BEAR, MOUNTAIN, MOUNTAIN, seconds=10.0)
    agent.face({ME: agent.planner._deck, THEM: [{**c, "id": f"t{i}", "quantity": 1, "section": "main"}
                                               for i, c in enumerate((CANNON, WURM, MOUNTAIN))]}, [])
    response = asyncio.run(agent.make_decision(asked))
    assert response.action_id == "o2" and agent.value_counters["name.weighed"] == 1
    assert "Cannon" in str((agent.last_decision_explanation or {})["reason"])


MORPH: dict[str, Any] = {"name": "Morph", "typeLine": "Instant", "manaCost": "{0}", "rules": [{
    "kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "addMana", "player": YOU, "mana": {"kind": "chooseColors", "amount": 2}}]}]}


def _colours(asked: Any) -> Any:
    options = [{"id": f"add-{c}", "kind": "chooseResolution", "cardInstanceId": "s1", "label": f"Add {c}",
                "decisions": {"manaChoice": list(c)}} for c in ("WW", "WR", "GG", "RR")]
    return type(asked)("r", ME, {**asked.raw, "options": options, "choice": None}, asked.game)


def test_a_spell_adds_the_colours_the_plan_cast_it_for() -> None:
    net = build_petri_net([MORPH, SHOCK, GROWTH] * 7, [BEAR] * 20)
    cast = net.transitions["cast:me:Morph:GG"]
    assert cast.provenance["colours"] == "GG" and "colours" not in net.transitions["cast:me:Shock"].provenance
    agent = tree_agent(Stub(), MORPH, SHOCK, GROWTH, MOUNTAIN, seconds=2.0)
    plan = [Step(cast.id), Step("cast:me:Shock")]
    assert agent.planner._first_action(net, plan) is plan[0]
    agent.planner._first_action(net, [])  # (a pass while the spell is on the stack)
    asked = _colours(choice(MORPH, "resolutionChoice", "x", [], theirs=[]))
    assert asyncio.run(agent.make_decision(asked)).action_id == "add-GG"
    assert agent.planner.counters["planned.spellColours"] == 1


def test_the_colours_no_plan_chose_are_those_that_do_the_most(monkeypatch: pytest.MonkeyPatch) -> None:
    # a copy asks for its colours: two red mana cast the burn spell of my hand that wins
    asked = _colours(choice(MORPH, "resolutionChoice", "x", [], theirs=[]))
    asked.game.raw["players"][0]["hand"] = [{"instanceId": "h1", "owner": ME, "controller": ME, "definition": SHOCK}]
    asked.game.raw["players"][1]["life"] = 4
    asked.game.raw["players"][0]["battlefield"] = []
    monkeypatch.setattr(net_tree, "DEALS", 12)  # (a number of playouts ends the search, not the clock)
    agent = tree_agent(Stub(), MORPH, SHOCK, GROWTH, MOUNTAIN, seconds=600.0)
    net_ready(agent, asked)
    assert asyncio.run(agent.make_decision(asked)).action_id == "add-RR"
    assert agent.value_counters["mana.weighed"] == 1


def test_a_name_not_in_sight_is_stated_when_the_engine_takes_it() -> None:
    giant = {**WURM, "name": "Giant"}
    asked = choice(WHISPER, "resolutionChoice", "resolutionCardName", ["Bear", "Mountain"], theirs=[])
    them = asked.game.raw["players"][1]
    them["battlefield"] = [card(f"l{i}", MOUNTAIN, THEM) for i in range(3)]
    them["hand"] = [{"instanceId": "g1", "definition": {"name": "Hidden card"}}]
    agent = tree_agent(Stub(), WHISPER, BEAR, MOUNTAIN, MOUNTAIN, seconds=10.0)
    agent.face({ME: agent.planner._deck, THEM: [{**giant, "id": f"t{i}", "quantity": 1, "section": "main"} for i in range(4)]}, [])
    assert asyncio.run(agent.make_decision(asked)).action_id in {"o0", "o1"}
    asked.raw["statedCardNames"] = True
    assert asyncio.run(agent.make_decision(asked)).action_id == "cardName:Giant"


def test_a_card_that_asks_a_name_is_played_for_what_its_best_name_does() -> None:
    # dead to the Cannon next turn, unless the Seal is cast and names it
    asked = facing_the_wurm(resolved=False, options=[PASS, {
        "id": "seal", "kind": "castSpell", "label": "Cast Seal from hand", "cardInstanceId": "s1"}])
    me, them = asked.game.raw["players"]
    me["hand"], them["battlefield"] = [{"instanceId": "s1", "definition": {**SEAL}}], [
        {**card("c1", CANNON, THEM), "tapped": True}]
    agent = tree_agent(Stub(), SEAL, BEAR, MOUNTAIN, MOUNTAIN, seconds=10.0)
    agent.face({ME: agent.planner._deck, THEM: [{**c, "id": f"t{i}", "quantity": 1, "section": "main"}
                                               for i, c in enumerate((CANNON, BEAR, MOUNTAIN))]}, [])
    assert asyncio.run(agent.make_decision(asked)).action_id == "seal"
    assert agent._naming == ("Seal", "Cannon")
    # with no time to weigh the names again, the one it was cast for
    agent._gains = lambda *_: {}  # type: ignore[method-assign]
    again = choice(SEAL, "replacementChoice", "chosenCardName", ["Bear", "Cannon"], theirs=[card("c1", CANNON, THEM)])
    assert asyncio.run(agent.make_decision(again)).action_id == "o1"


def test_a_spell_discards_the_name_it_hurts_the_most_to_lose() -> None:
    giant = {**WURM, "name": "Giant"}
    asked = choice(WHISPER, "resolutionChoice", "resolutionCardName", ["Bear", "Giant", "Mountain"], theirs=[])
    them = asked.game.raw["players"][1]
    them["battlefield"] = [card(f"l{i}", MOUNTAIN, THEM) for i in range(3)]
    them["hand"] = [{"instanceId": "g1", "definition": {**giant}}]
    asked.game.raw["events"] = [{"kind": "spellCast", "cardInstanceId": "s1", "detail": {"targets": {
        "targetPlayer": {"player": {"playerId": THEM}}}}}]
    agent = tree_agent(Stub(), WHISPER, BEAR, MOUNTAIN, MOUNTAIN, seconds=10.0)
    agent.face({ME: agent.planner._deck, THEM: [{**c, "id": f"t{i}", "quantity": 1, "section": "main"}
                                               for i, c in enumerate((giant, BEAR, MOUNTAIN))]}, [])
    assert asyncio.run(agent.make_decision(asked)).action_id == "o1"


def test_the_creature_type_shrunk_is_one_the_opponent_plays() -> None:
    small = {**BEAR, "name": "Whelp", "typeLine": "Creature — Whelp", "power": "4", "toughness": "1"}
    asked = choice(PLAGUE, "replacementChoice", "chosenCreatureType", ["Bear", "Carrier", "Whelp"], theirs=[card("c1", small, THEM)])
    agent = tree_agent(Stub(), PLAGUE, BEAR, MOUNTAIN, MOUNTAIN, seconds=10.0)
    agent.face({ME: agent.planner._deck, THEM: [{**c, "id": f"t{i}", "quantity": 1, "section": "main"}
                                               for i, c in enumerate((small, MOUNTAIN))]}, [])
    assert asyncio.run(agent.make_decision(asked)).action_id == "o2"


def test_what_a_card_does_with_the_name_it_asks() -> None:
    assert [what_it_does(c) for c in (SEAL, WHISPER, PLAGUE, BEAR)] == ["keeps", "discards", "shrinks", None]
    assert PASS["kind"] == "passPriority"
