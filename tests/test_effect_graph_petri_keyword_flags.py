"""Keywords read as flags, from hand-built Engine IR: a keyword a team gains from the cards of a
graveyard, keyword counters copied from a target or given as the creature enters, lifelink from a
static, indestructible; and creatures that enter tapped."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "target"}
END_OF_TURN = {"kind": "untilEndOfCurrentTurn"}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _has(keyword: str) -> dict[str, Any]:
    return {"kind": "hasKeyword", "value": keyword}


def _creature(name: str, *keywords: str, power: str = "2", toughness: str = "2", types: str = "Creature — Bear",
              rules: list[Any] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": types, "manaCost": "{G}", "power": power, "toughness": toughness,
            "rules": [*({"kind": "keywordAbility", "source": SELF, "ability": {"kind": k}} for k in keywords), *(rules or [])]}


def _targets(where: Any = CREATURE, minimum: int = 1, **more: Any) -> dict[str, Any]:
    return {"kind": "castingDeclaration", "decisions": [
        {"id": "target", "kind": "chooseTargets", "minimum": minimum, "maximum": 1,
         "candidates": {"kind": "permanents", "where": where, **more}}]}


MURDER: dict[str, Any] = {"name": "Murder", "typeLine": "Instant", "manaCost": "{G}", "rules": [
    {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "destroyPermanent", "permanent": TARGET}],
     "declaration": _targets()}]}


def _marking(net: Any, places: dict[str, float], active: str = "me", step: str = "main1") -> dict[str, float]:
    return {**initial_marking(net, active=active, step=step), "lib:me": 20, "lib:opponent": 20, "mana:me": 5,
            "mana:me:G": 5, "mana:opponent": 5, "mana:opponent:G": 5, **places}


def _enabled(net: Any, marking: dict[str, float], *kinds: str) -> list[Any]:
    return [t for t in net.enabled_transitions(marking) if t.kind in kinds]


def _resolved(net: Any, marking: dict[str, float]) -> dict[str, float]:
    """Every trigger and spell waiting resolved, the first way offered."""
    marking = net.settle(marking)
    while waiting := _enabled(net, marking, "trigger", "resolve"):
        marking = net.settle(net.fire(marking, waiting[0]))
    return marking


def _team_grant() -> dict[str, Any]:
    def when(keyword: str) -> dict[str, Any]:
        return {"kind": "conditional", "else": [], "condition": {
            "kind": "compare", "operator": ">=", "right": _n(1), "left": {
                "kind": "countCards", "zone": {"kind": "graveyard", "player": CONTROLLER},
                "where": {"kind": "and", "operands": [CREATURE, _has(keyword)]}}},
            "then": [{"kind": "grantKeyword", "keyword": keyword, "duration": END_OF_TURN,
                      "object": {"kind": "eachPermanent", "player": CONTROLLER, "where": CREATURE}}]}

    return {"name": "Echo", "typeLine": "Enchantment", "manaCost": "{G}", "rules": [
        {"kind": "triggeredAbility", "source": SELF, "effects": [when(k) for k in ("flying", "lifelink", "menace")],
         "event": {"kind": "stepBegan", "step": "beginningOfCombat", "player": CONTROLLER}}]}


def test_a_team_gains_the_keywords_of_its_graveyard_until_end_of_turn() -> None:
    net = build_petri_net([_team_grant()] * 5 + [_creature("Bear")] * 10 + [_creature("Bird", "flying", "lifelink")] * 5,
                          [_creature("Wall")] * 20)
    trigger = net.transitions["trigger:me:Echo:0"]
    assert net.fire({"trig:me:Echo:0": 1.0, "gy:me:Bear": 1.0}, trigger).get("team:me:flying", 0) == 0
    flagged = net.fire({"trig:me:Echo:0": 1.0, "gy:me:Bird": 2.0}, trigger)
    assert flagged["team:me:flying"] == 1 and flagged["team:me:lifelink"] == 1

    block = next(t for t in net.transitions.values() if t.kind == "block" and t.id.startswith("block:me:Bear:"))
    prohibited = [g for g in block.guards if g.place == "team:me:flying"]
    assert prohibited and not prohibited[0].holds(flagged) and prohibited[0].holds({})
    hit = next(t for t in net.transitions.values() if t.kind == "hit" and any("me:Bear" in p for p, _ in (*t.inputs, *t.reads)))
    assert sum(w.value(flagged) for p, w in hit.outputs if p == "lifeGained:me") == 2
    assert sum(w.value({}) for p, w in hit.outputs if p == "lifeGained:me") == 0
    assert "team:me:flying" in net.transitions["pass:me:cleanup"].resets
    assert not any("+" in kind for _, kind in net.kinds)  # flags: no kind of their own


def test_an_opponents_keyword_no_flag_reads_marks_the_position_approximate() -> None:
    net = build_petri_net([_creature("Bear")] * 20, [_team_grant()] * 10 + [_creature("Brute", "menace")] * 10)
    weight = next(w for p, w in net.transitions["trigger:opponent:Echo:0"].outputs if p == "approxKeywords")
    assert weight.value({"gy:opponent:Brute": 2}) == 1 and weight.value({}) == 0


def _copier() -> dict[str, Any]:
    def copies(keyword: str, counter: str) -> dict[str, Any]:
        return {"kind": "conditional", "else": [], "condition": {"kind": "and", "operands": [
            {"kind": "objectMatchesFilter", "object": TARGET, "where": _has(keyword)},
            {"kind": "objectMatchesFilter", "object": SELF, "where": {"kind": "not", "operand": _has(keyword)}}]},
            "then": [{"kind": "putCounters", "counter": counter, "count": _n(1), "permanent": SELF}]}

    return _creature("Mimic", rules=[
        {"kind": "triggeredAbility", "source": SELF, "declaration": _targets(excludeSource=True),
         "event": {"kind": "oneOf", "events": [{"kind": "enterBattlefield", "object": SELF},
                                               {"kind": "declaredAttacker", "object": SELF}]},
         "effects": [copies("flying", "flying"), copies("firstStrike", "first strike")]}])


def test_keyword_counters_are_those_the_target_has() -> None:
    net = build_petri_net([_copier()] * 10 + [_creature("Bird", "flying")] * 5 + [_creature("Bear")] * 5,
                          [_creature("Wall")] * 20)
    marking = net.settle(net.fire(_marking(net, {
        "hand:me": 1, "hand:me:Mimic": 1, "bf:me:Bird": 1, "bf:me:Bear": 1, "creatures:me": 2, "perms:me": 2}), "cast:me:Mimic"))
    assert marking.get("trig:me:Mimic:0") == 1
    choices = {t.provenance.get("target"): t for t in _enabled(net, marking, "trigger")}
    assert set(choices) == {None, "Bird"}  # the Bear has nothing to give
    flying = net.settle(net.fire(marking, choices["Bird"]))
    assert flying.get("pctr:me:Mimic:flying") == 1 and not flying.get("pctr:me:Mimic:first strike")
    again = net.settle(net.fire({**flying, "trig:me:Mimic:0": 1}, choices["Bird"]))
    assert again.get("pctr:me:Mimic:flying") == 1  # it has it now
    block = next(t for t in net.transitions.values() if t.kind == "block" and t.id.startswith("block:me:Mimic:"))
    guard = next(g for g in block.guards if g.place == "pctr:me:Mimic:flying")
    assert guard.holds({}) and not guard.holds(flying)


def test_a_creature_card_discarded_as_it_enters_gives_its_keyword_counters_and_cards() -> None:
    def gives(keyword: str, counter: str) -> dict[str, Any]:
        return {"kind": "conditional", "else": [], "then": [{"kind": "putEnteringCounters", "counter": counter, "count": _n(1)}],
                "condition": {"kind": "compare", "operator": ">=", "right": _n(1), "left": {
                    "kind": "countDecisionCardsMatching", "decisionId": "discarded", "where": _has(keyword)}}}

    rex = _creature("Rex", power="6", toughness="6", rules=[
        {"kind": "replacementEffect", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
         "decisions": [{"id": "discarded", "kind": "chooseEntryObjects", "zone": "hand", "where": CREATURE}],
         "replacement": [{"kind": "discardEntryChoices", "decisionId": "discarded"},
                         gives("flying", "flying"), gives("haste", "haste")]},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
         "effects": [{"kind": "drawCards", "player": CONTROLLER, "count": {"kind": "countCounters", "object": SELF}}]}])
    net = build_petri_net([rex] * 5 + [_creature("Phoenix", "flying", "haste")] * 5 + [_creature("Bear")] * 10, [])
    assert "quantity:countCounters" not in net.unclassified
    marking = _marking(net, {"hand:me": 3, "hand:me:Rex": 1, "hand:me:Phoenix": 1, "hand:me:Bear": 1})
    casts = {t.provenance.get("entryDiscard"): t for t in _enabled(net, marking, "cast") if t.card == "Rex"}
    assert set(casts) == {None, "Phoenix"}
    plain = net.fire(marking, casts[None])
    assert not plain.get("drawReq:me") and net.settle(plain).get("new:me:Rex") == 1
    fed = net.fire(marking, casts["Phoenix"])
    assert fed.get("drawReq:me") == 2 and fed.get("gy:me:Phoenix") == 1
    assert net.settle(fed).get("bf:me:Rex") == 1  # haste: ready at once


def test_a_static_gives_lifelink_to_the_others_of_a_type_while_it_is_there() -> None:
    lord = _creature("Lord", types="Creature — Cat", rules=[{"kind": "staticAbility", "source": SELF, "modifiers": [
        {"kind": "grantKeyword", "keyword": "lifelink", "objects": {
            "kind": "permanents", "controller": CONTROLLER, "excludeSource": True,
            "where": {"kind": "subtypeContains", "value": "Cat"}}}]}])
    net = build_petri_net([lord] * 5 + [_creature("Kitten", types="Creature — Cat")] * 10 + [_creature("Bear")] * 5, [])
    assert "modifier:grantKeyword" not in net.unclassified
    presence = {p: 1.0 for p, _ in net.cards["me:Lord"]["presence"]}

    def gained(kind: str, marking: dict[str, float]) -> float:
        hit = next(t for t in net.transitions.values() if t.kind == "hit" and
                   any(p.endswith(f":me:{kind}") for p, _ in (*t.inputs, *t.reads)))
        return sum(w.value(marking) for p, w in hit.outputs if p == "lifeGained:me")

    assert gained("Kitten", presence) == 2 and gained("Kitten", {}) == 0
    assert gained("Bear", presence) == 0 and gained("Lord", presence) == 0


def _savior() -> dict[str, Any]:
    return _creature("Savior", power="1", toughness="1", rules=[
        {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
         "declaration": _targets(controller=CONTROLLER, excludeSource=True),
         "effects": [{"kind": "grantKeyword", "keyword": "indestructible", "object": TARGET, "duration": END_OF_TURN}]}])


def test_a_creature_made_indestructible_survives_destruction_and_damage_until_cleanup() -> None:
    net = build_petri_net([_savior()] * 10 + [_creature("Bear")] * 10, [MURDER] * 10 + [_creature("Ogre")] * 10)
    assert not any(k.startswith("grant:") for k in net.unclassified)
    marking = net.settle(_marking(net, {"bf:me:Savior": 1, "bf:me:Bear": 1, "creatures:me": 2, "perms:me": 2}))
    saves = [t for t in _enabled(net, marking, "activate") if t.card == "Savior"]
    assert {t.provenance.get("kind") for t in saves} == {"Bear"}
    saved = net.settle(net.fire(marking, saves[0]))
    assert saved.get("indestEot:me:Bear") == 1

    def survives(marking: dict[str, float]) -> bool:
        fought = {**marking, "bf:me:Bear": 0, "blocking:me:Bear": 1, "dmg:me:Bear": 2}
        return not net.settle(fought).get("gy:me:Bear")

    assert survives(saved) and not survives(marking)
    kills = [t for t in net.transitions.values() if t.card == "Murder" and t.provenance.get("target") == "Bear"
             and any(p == "gy:me:Bear" for p, _ in t.outputs)]
    assert kills and all(any(g.place == "indestEot:me:Bear" and not g.holds(saved) for g in t.guards) for t in kills)
    assert "indestEot:me:Bear" in net.transitions["pass:me:cleanup"].resets
    gone = net.settle({**saved, "bf:me:Bear": 0, "creatures:me": 0, "perms:me": 0})
    assert not gone.get("indestEot:me:Bear")  # it left: another one is not


def test_a_spell_held_on_the_stack_resolves_doing_nothing_to_an_indestructible_target() -> None:
    net = build_petri_net([MURDER] * 20, [_savior()] * 10 + [_creature("Bear")] * 10)
    held = [mark for mark, steps in net.resolvers.items() if "Murder" in mark and mark.endswith("Bear")
            and any(s.id.endswith("~indestructible") for s in steps)]
    assert held
    for mark in held:
        spent = next(s for s in net.resolvers[mark] if s.id.endswith("~indestructible"))
        assert not any(p.startswith(("bf:opponent:", "creatures:opponent")) for p, _ in spent.inputs)
        assert any(g.place == "indestEot:opponent:Bear" and g.op == ">=" for g in spent.guards)


def test_a_creature_printed_indestructible_has_no_move_that_destroys_it() -> None:
    net = build_petri_net([_creature("Golem", "indestructible"), _creature("Bear")] * 10,
                          [MURDER] * 10 + [_creature("Ogre")] * 10)
    destroyed = {t.provenance.get("target") for t in net.transitions.values() if t.card == "Murder"
                 and any(p.startswith("gy:me:") for p, _ in t.outputs)}
    assert "Bear" in destroyed and "Golem" not in destroyed
    marking = _marking(net, {"blocking:me:Golem": 1, "creatures:me": 1, "perms:me": 1, "dmg:me:Golem": 5})
    assert net.settle(marking).get("blocking:me:Golem") == 1


def test_a_creature_that_makes_itself_indestructible_and_taps_itself() -> None:
    elf = _creature("Shield Elf", rules=[
        {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payLife", "amount": _n(1)}],
         "effects": [{"kind": "grantKeyword", "keyword": "indestructible", "object": SELF, "duration": END_OF_TURN},
                     {"kind": "tapPermanent", "permanent": SELF}]}])
    net = build_petri_net([elf] * 20, [_creature("Bear")] * 20)
    moves = [t for t in net.transitions.values() if t.kind == "activate"]
    assert moves and not any(t.provenance.get("target") for t in moves)  # "tap it" aims at nothing
    marking = net.settle(_marking(net, {"bf:me:Shield Elf": 1, "creatures:me": 1, "perms:me": 1}))
    after = net.settle(net.fire(marking, _enabled(net, marking, "activate")[0]))
    assert after.get("tapped:me:Shield Elf") == 1 and after.get("indestEot:me:Shield Elf") == 1


@pytest.mark.parametrize("watched, zone", [(True, "tapped"), (False, "new")])
def test_creatures_of_the_opponent_enter_tapped_while_the_static_is_there(watched: bool, zone: str) -> None:
    consuls = {"name": "Consuls", "typeLine": "Enchantment", "manaCost": "{W}", "rules": [
        {"kind": "staticAbility", "source": SELF, "modifiers": [{
            "kind": "permanentsEnterTapped", "objects": {"kind": "permanents", "where": CREATURE, "controller": {
                "kind": "opponentsOf", "player": CONTROLLER}}}]}]}
    net = build_petri_net([consuls] * 20, [_creature("Bear")] * 20)
    assert "modifier:permanentsEnterTapped" not in net.unclassified
    there = {p: 1.0 for p, _ in net.cards["me:Consuls"]["presence"]} if watched else {}
    marking = net.settle(_marking(net, {**there, "bf:me:Consuls": float(watched), "perms:me": float(watched),
                                        "hand:opponent": 1, "hand:opponent:Bear": 1}, active="opponent"))
    after = net.settle(net.fire(marking, "cast:opponent:Bear"))
    assert after.get(f"{zone}:opponent:Bear") == 1 and after.get("creatures:opponent") == 1
