"""Shapes of rules read from hand-built Engine IR: "choose one" triggers, conditions counted over a
turn, cards that come back or may be cast from exile, a target's power as life, effects each target
player performs."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
OPPONENTS = {"kind": "opponentsOf", "player": CONTROLLER}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "target"}
ENTERS = {"kind": "enterBattlefield", "object": SELF}
END_STEP = {"kind": "stepBegan", "step": "endStep", "player": CONTROLLER}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _card(name: str, types: str, rules: list[Any], **more: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": types, "manaCost": "{G}", "rules": rules, **more}


def _creature(name: str, rules: list[Any] | None = None, power: str = "2") -> dict[str, Any]:
    return _card(name, "Creature — Bear", rules or [], power=power, toughness="2")


def _trigger(event: Any, effects: list[Any], **more: Any) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": event, "effects": effects, **more}


def _targets(where: Any = CREATURE, minimum: int = 1, **more: Any) -> dict[str, Any]:
    return {"kind": "castingDeclaration", "decisions": [
        {"id": "target", "kind": "chooseTargets", "minimum": minimum, "maximum": 1,
         "candidates": {"kind": "permanents", "where": where, **more}}]}


def _gain(amount: int) -> dict[str, Any]:
    return {"kind": "gainLife", "player": CONTROLLER, "amount": _n(amount)}


def _compare(left: dict[str, Any], least: int) -> dict[str, Any]:
    return {"kind": "compare", "operator": ">=", "left": left, "right": _n(least)}


def _marking(net: Any, places: dict[str, float], step: str = "main1", active: str = "me") -> dict[str, float]:
    return {**initial_marking(net, active=active, step=step), "lib:me": 20, "lib:opponent": 20, "mana:me": 5,
            "mana:me:G": 5, "mana:opponent": 5, "mana:opponent:G": 5, **places}


def _enabled(net: Any, marking: dict[str, float], *kinds: str) -> list[Any]:
    return [t for t in net.enabled_transitions(marking) if t.kind in kinds]


def _resolved(net: Any, marking: dict[str, float]) -> dict[str, float]:
    marking = net.settle(marking)
    while waiting := _enabled(net, marking, "trigger", "resolve"):
        marking = net.settle(net.fire(marking, waiting[0]))
    return marking


def test_a_choose_one_trigger_does_one_of_its_modes() -> None:
    def mode(name: str, effects: list[Any]) -> dict[str, Any]:
        return {"kind": "conditional", "then": effects, "else": [],
                "condition": {"kind": "selectionContains", "value": name,
                              "selection": {"kind": "decisionResult", "decisionId": "modes"}}}

    left = {"kind": "countEventsThisTurn", "event": "permanentLeftBattlefield", "player": CONTROLLER, "where": CREATURE}
    knight = _creature("Knight", [_trigger(ENTERS, [
        mode("mode1", [{"kind": "putCounters", "counter": "+1/+1", "count": left, "permanent": SELF}]),
        mode("mode2", [_gain(3)]),
        mode("mode3", [{"kind": "drawCards", "player": CONTROLLER, "count": _n(1)}])],
        declaration={"kind": "castingDeclaration", "decisions": [
            {"id": "modes", "kind": "chooseModes", "minimum": 1, "maximum": 1, "options": ["mode1", "mode2", "mode3"]}]})])
    net = build_petri_net([knight] * 20, [])
    marking = net.settle(net.fire(_marking(net, {"hand:me": 1, "hand:me:Knight": 1, "creaturesLeft:me": 2}), "cast:me:Knight"))
    assert not marking.get("lifeGained:me") and marking.get("trig:me:Knight:0") == 1
    done = {t.provenance.get("mode"): net.settle(net.fire(marking, t)) for t in _enabled(net, marking, "trigger")}
    assert set(done) == {"mode1", "mode2", "mode3"}
    assert done["mode1"].get("boost:me:Knight") == 2 and not done["mode1"].get("lifeGained:me")
    assert done["mode2"].get("lifeGained:me") == 3 and not done["mode2"].get("boost:me:Knight")


def test_an_end_step_trigger_waits_on_the_life_gained_this_turn() -> None:
    cleric = _creature("Cleric", [_trigger(END_STEP, [{
        "kind": "conditional", "else": [], "then": [{"kind": "loseLife", "player": OPPONENTS, "amount": _n(1)}],
        "condition": _compare({"kind": "lifeGainedThisTurn", "player": CONTROLLER}, 3)}])])
    net = build_petri_net([cleric] * 20, [])
    board = {"bf:me:Cleric": 1.0, "creatures:me": 1.0, "perms:me": 1.0}

    def lost(places: dict[str, float]) -> float:
        marking = _marking(net, {**board, **places}, step="main2")
        return _resolved(net, net.fire(marking, "pass:me:main2")).get("lifeLost:opponent", 0)

    assert lost({"lifeGained:me": 3}) == 1 and lost({"lifeGained:me": 2}) == 0
    assert lost({"lifeGained:me": 5, "gainedAtTurn:me": 4}) == 0  # four of them on an earlier turn


def test_an_end_step_trigger_waits_on_a_card_exiled_this_turn() -> None:
    judge = _creature("Judge", [_trigger(END_STEP, [
        {"kind": "putCounters", "counter": "+1/+1", "count": _n(1), "permanent": SELF}],
        condition=_compare({"kind": "countEventsThisTurn", "event": "cardEnteredExile", "where": None}, 1))])
    path = _card("Path", "Instant", [{"kind": "spellAbility", "source": SELF, "declaration": _targets(),
                                      "effects": [{"kind": "exilePermanent", "permanent": TARGET}]}])
    net = build_petri_net([judge] * 10 + [path] * 10, [_creature("Bear")] * 20)
    assert not any(k.startswith("condition:") for k in net.unclassified)
    marking = net.settle(_marking(net, {
        "bf:me:Judge": 1, "creatures:me": 1, "perms:me": 1, "bf:opponent:Bear": 1, "creatures:opponent": 1,
        "perms:opponent": 1, "hand:me": 1, "hand:me:Path": 1}, step="main2"))
    assert not _resolved(net, net.fire(marking, "pass:me:main2")).get("ctr:me:Judge")
    exile = next(t for t in _enabled(net, marking, "cast") if t.provenance.get("target") == "Bear")
    after = _resolved(net, net.fire(marking, exile))
    assert after.get("exiledThisTurn") == 1
    assert _resolved(net, net.fire(after, "pass:me:main2")).get("ctr:me:Judge") == 1


def test_an_ability_with_a_counter_condition_waits_for_the_counters() -> None:
    quest = _card("Quest", "Enchantment", [
        _trigger({"kind": "permanentEntered", "player": CONTROLLER, "where": CREATURE},
                 [{"kind": "putCounters", "counter": "quest", "count": _n(1), "permanent": SELF}]),
        _trigger(END_STEP, [_gain(4)], condition={"kind": "objectMatchesFilter", "object": SELF, "where": {
            "kind": "hasCounter", "counter": "quest", "minimum": 2}})])
    net = build_petri_net([quest] * 20, [])
    for counters, gained in ((1, 0), (2, 4)):
        marking = _marking(net, {"bf:me:Quest": 1, "perms:me": 1, "pctr:me:Quest:quest": counters}, step="main2")
        assert _resolved(net, net.fire(marking, "pass:me:main2")).get("lifeGained:me", 0) == gained


def _undying_light() -> dict[str, Any]:
    return _creature("Light", [
        _trigger(END_STEP, [_gain(1)]),
        _trigger({"kind": "permanentDied", "object": SELF}, [
            {"kind": "moveCards", "cards": {"kind": "triggeringCard"}, "bind": "back",
             "to": {"kind": "battlefield", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}, "tapped": False}},
            {"kind": "bind", "id": "it", "value": {"kind": "singleBoundObject", "binding": "back"}},
            {"kind": "setCardTypes", "cardTypes": ["Enchantment"], "duration": {"kind": "permanent"},
             "object": {"kind": "boundObjects", "binding": "it"}}],
            condition={"kind": "objectMatchesFilter", "object": SELF, "where": CREATURE})])


def test_a_creature_that_returns_as_an_enchantment_keeps_its_other_abilities() -> None:
    net = build_petri_net([_undying_light()] * 20, [_creature("Bear")] * 20)
    assert "trigger:eventCard:effects" not in net.unclassified
    marking = _marking(net, {"blocking:me:Light": 1, "creatures:me": 1, "perms:me": 1, "dmg:me:Light": 2}, step="main2")
    after = _resolved(net, marking)
    back = "bf:me:Light (no creature)"
    assert after.get(back) == 1 and not after.get("creatures:me") and after.get("perms:me") == 1 and not after.get("gy:me")
    assert _resolved(net, net.fire(after, "pass:me:main2")).get("lifeGained:me") == 1
    assert not any(t.card == "Light (no creature)" and t.kind in {"cast", "attack", "block"} for t in net.transitions.values())


def _observed(card: dict[str, Any], zone: str, **more: Any) -> dict[str, Any]:
    empty: dict[str, Any] = {"life": 20, "hand": [], "battlefield": [], "graveyard": [], "exile": [], "library": []}
    entry = {"instanceId": "c1", "definition": card, "owner": "p1", "controller": "p1"}
    return {"playerId": "p1", "observation": {
        "turnNumber": 3, "activePlayerId": "p1", "step": "main1",
        "players": [{"id": "p1", **empty, zone: [entry]}, {"id": "p2", **empty}], **more}}


def test_the_reader_places_a_creature_whose_types_were_set() -> None:
    light = _undying_light()
    net = build_petri_net([light] * 20, [])
    changed = {**light, "rules": [*light["rules"], {"kind": "cardTypeSetModification", "cardTypes": ["Enchantment"]}]}
    marking = marking_from_decision(net, _observed(changed, "battlefield"))
    assert marking.get("bf:me:Light (no creature)") == 1 and not marking.get("creatures:me")
    assert not marking_from_decision(net, _observed(light, "battlefield")).get("bf:me:Light (no creature)")


def _bender() -> dict[str, Any]:
    return _card("Bender", "Enchantment", [_trigger(ENTERS, [
        {"kind": "exilePermanent", "permanent": TARGET, "bind": "gone"},
        {"kind": "grantPermission", "player": {"kind": "ownerOf", "object": {"kind": "permittedCard"}},
         "duration": {"kind": "whileInExile"},
         "action": {"kind": "cast", "alternativeManaCost": "{2}", "normalCostsApply": True, "normalTimingApplies": True,
                    "card": {"kind": "boundObject", "binding": "gone"}}}], declaration=_targets(minimum=0))])


def test_an_exiled_creature_its_owner_may_cast_again() -> None:
    bear = _creature("Bear", [_trigger(ENTERS, [_gain(1)])])
    net = build_petri_net([_bender()] * 20, [bear] * 20)
    marking = net.settle(_marking(net, {"hand:me": 1, "hand:me:Bender": 1, "bf:opponent:Bear": 1,
                                        "creatures:opponent": 1, "perms:opponent": 1}))
    exile = next(t for t in _enabled(net, marking, "cast") if t.provenance.get("target") == "Bear")
    after = _resolved(net, net.fire(marking, exile))
    assert after.get("recast:opponent:Bear") == 1 and after.get("exile:opponent") == 1
    theirs = _marking(net, {"recast:opponent:Bear": 1, "exile:opponent": 1}, active="opponent")
    casts = [t for t in _enabled(net, theirs, "cast") if t.provenance.get("from") == "exile"]
    assert casts
    cast = _resolved(net, net.fire(theirs, casts[0]))
    assert cast.get("new:opponent:Bear") == 1 and not cast.get("exile:opponent") and cast.get("lifeGained:opponent") == 1

    mine = build_petri_net([bear] * 20 + [_bender()] * 5, [])
    permission = {"action": "cast", "cardInstanceId": "c1", "whileInZone": "exile", "playerId": "p1"}
    assert marking_from_decision(mine, _observed(bear, "exile", permissions=[permission])).get("recast:me:Bear") == 1
    assert not marking_from_decision(mine, _observed(bear, "exile")).get("recast:me:Bear")


def test_the_targets_controller_gains_life_equal_to_its_power() -> None:
    swords = _card("Swords", "Instant", [{"kind": "spellAbility", "source": SELF, "declaration": _targets(), "effects": [
        {"kind": "bind", "id": "who", "value": {"kind": "controllerOf", "object": TARGET}},
        {"kind": "bind", "id": "power", "value": {"kind": "maximum", "operands": [{"kind": "powerOf", "object": TARGET}, _n(0)]}},
        {"kind": "exilePermanent", "permanent": TARGET},
        {"kind": "gainLife", "player": {"kind": "boundValue", "id": "who"}, "amount": {"kind": "boundValue", "id": "power"}}]}])
    net = build_petri_net([swords] * 10 + [_creature("Cub", power="1")] * 10, [_creature("Giant", power="5")] * 20)
    assert "quantity:boundValue" not in net.unclassified
    marking = net.settle(_marking(net, {"hand:me": 1, "hand:me:Swords": 1, "bf:opponent:Giant": 1, "creatures:opponent": 1,
                                        "perms:opponent": 1, "bf:me:Cub": 1, "creatures:me": 1, "perms:me": 1}))
    gains = {}
    for t in _enabled(net, marking, "cast"):
        after = _resolved(net, net.fire(marking, t))
        gains[t.provenance.get("target")] = (after.get("lifeGained:me", 0), after.get("lifeGained:opponent", 0))
    assert gains == {"Giant": (0, 5), "Cub": (1, 0)}


def test_a_land_destroys_a_nonbasic_land() -> None:
    waste = {"name": "Waste", "typeLine": "Land", "rules": [
        {"kind": "activatedAbility", "source": SELF,
         "costs": [{"kind": "tap", "object": SELF}, {"kind": "sacrificePermanent", "permanent": SELF}],
         "effects": [{"kind": "destroyPermanent", "permanent": TARGET}],
         "declaration": _targets({"kind": "and", "operands": [
             {"kind": "not", "operand": {"kind": "typeLineContains", "value": "Basic"}},
             {"kind": "cardTypeContains", "value": "Land"}]})}]}
    dual = {"name": "Dual", "typeLine": "Land — Forest", "rules": []}
    forest = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}
    net = build_petri_net([waste] * 20, [dual] * 10 + [forest] * 10)
    assert "edge:targets:lands" not in net.unclassified
    marking = net.settle(_marking(net, {"bf:me:Waste": 1, "lands:me": 1, "perms:me": 1, "bf:opponent:Dual": 1,
                                        "tapped:opponent:Forest": 1, "lands:opponent": 2, "perms:opponent": 2}))
    moves = _enabled(net, marking, "activate")
    assert {t.provenance.get("target") for t in moves} == {"Dual"}
    after = net.settle(net.fire(marking, moves[0]))
    assert after.get("lands:opponent") == 1 and after.get("gy:opponent:Dual") == 1 and after.get("gy:me:Waste") == 1


def test_a_card_returns_itself_from_the_graveyard_to_the_hand() -> None:
    ghoul = _creature("Ghoul", [{
        "kind": "activatedAbility", "source": SELF, "activationZone": "graveyard",
        "costs": [{"kind": "payMana", "manaCost": "{1}{G}"}], "effects": [
            {"kind": "moveCards", "cards": SELF, "from": {"kind": "graveyard", "player": CONTROLLER},
             "to": {"kind": "hand", "player": CONTROLLER}}]}])
    net = build_petri_net([ghoul] * 10 + [_creature("Bear")] * 10, [])
    marking = net.settle(_marking(net, {"gy:me": 2, "gy:me:Ghoul": 1, "gy:me:Bear": 1}))
    after = net.settle(net.fire(marking, _enabled(net, marking, "activate")[0]))
    assert after.get("hand:me:Ghoul") == 1 and after.get("hand:me") == 1
    assert after.get("gy:me") == 1 and after.get("gy:me:Bear") == 1
    assert not _enabled(net, net.settle(_marking(net, {"bf:me:Ghoul": 1, "creatures:me": 1, "perms:me": 1})), "activate")


def test_tokens_made_attacking_and_made_blocking() -> None:
    def cat(**more: Any) -> dict[str, Any]:
        return {"kind": "createTokens", "controller": CONTROLLER, "quantity": _n(1), **more, "token": {
            "types": ["Creature"], "subtypes": ["Cat"], "colors": ["White"], "abilities": [], "power": _n(1), "toughness": _n(1)}}

    king = _creature("King", [
        _trigger({"kind": "declaredAttacker", "object": SELF}, [cat(attacking=True)]),
        _trigger({"kind": "eventPattern", "lemma": "block", "subject": {"object": SELF, "role": "blocker"},
                  "counterpart": {"role": "attacker", "where": CREATURE}}, [cat(blockingAttacker={"kind": "combatCounterpart"})])])
    net = build_petri_net([king] * 20, [_creature("Bear")] * 20)
    assert "trigger:eventPattern" not in net.unclassified
    attacked = net.fire({"trig:me:King:0": 1.0}, "trigger:me:King:0")
    assert attacked.get("atk:me:Cat") == 1 and attacked.get("creatures:me") == 1
    blocked = net.fire({"trig:me:King:1": 1.0}, "trigger:me:King:1")
    assert blocked.get("creatures:me") == 1 and not blocked.get("blocking:me:Cat")  # out of the block: approximate
    assert any(p == "trig:me:King:1" for t in net.transitions.values() if t.kind == "block" for p, _ in t.outputs)


def test_target_players_each_perform_the_effect_themselves() -> None:
    def each(effect: dict[str, Any]) -> dict[str, Any]:
        return {"kind": "forEachPlayer", "bind": "who", "players": {"kind": "chosenTargets", "id": "players"},
                "effects": [{**effect, "performer": {"kind": "boundValue", "id": "who"}, "player": CONTROLLER}]}

    pact = _card("Pact", "Enchantment", [_trigger(ENTERS, [
        each({"kind": "mill", "count": _n(1)}), each({"kind": "loseLife", "amount": _n(1)})],
        declaration={"kind": "castingDeclaration", "decisions": [
            {"id": "players", "kind": "chooseTargets", "minimum": 0, "maximum": {"kind": "countPlayers"},
             "candidates": {"kind": "players"}}]})])
    net = build_petri_net([pact] * 20, [_creature("Bear")] * 20)
    after = _resolved(net, net.fire(_marking(net, {"hand:me": 1, "hand:me:Pact": 1}), "cast:me:Pact"))
    assert after.get("lifeLost:opponent") == 1 and after.get("lib:opponent") == 19
    assert not after.get("lifeLost:me") and after.get("lib:me") == 20


def test_a_mode_that_exiles_a_target_players_graveyard_takes_every_card() -> None:
    def mode(name: str, effect: dict[str, Any]) -> dict[str, Any]:
        return {"kind": "conditional", "then": [effect], "else": [], "condition": {
            "kind": "selectionContains", "value": name, "selection": {"kind": "decisionResult", "decisionId": "modes"}}}

    whole = {"kind": "moveCards", "to": {"kind": "exile"}, "cards": {"kind": "cardsInZone", "zone": {
        "kind": "graveyard", "player": {"kind": "chosenTarget", "id": "player"}}}}
    warden = _creature("Warden", [_trigger(ENTERS, [mode("mode1", _gain(2)), mode("mode2", whole)], declaration={
        "kind": "castingDeclaration", "decisions": [
            {"id": "modes", "kind": "chooseModes", "minimum": 1, "maximum": 1, "options": ["mode1", "mode2"]},
            {"id": "player", "kind": "chooseTargets", "minimum": 1, "maximum": 1, "candidates": {"kind": "players"}}]})])
    net = build_petri_net([warden] * 20, [_creature("Bear")] * 20)
    assert "quantity:all" not in net.unclassified
    for cards in (0, 3):
        after = net.fire({"trig:me:Warden:0": 1.0, "gy:opponent": cards, "gy:opponent:Bear": cards}, "trigger:me:Warden:0#mode2")
        assert after.get("exile:opponent", 0) == cards and not after.get("gy:opponent") and not after.get("gy:opponent:Bear")
