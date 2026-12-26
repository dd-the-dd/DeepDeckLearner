"""A permanent exiled and returned: at the next end step, inside an optional part of the effect, with a
counter on it, a permanent that is no creature; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
OWNER = {"kind": "ownerOf", "object": {"kind": "candidate"}}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
EXILE = {"kind": "exilePermanent", "bind": "exiled", "permanent": {"kind": "chosenTarget", "id": "target"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
CLERIC: dict[str, Any] = {  # when it enters, you gain 2 life
    "name": "Cleric", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": {"kind": "integer", "value": 2}}]}]}
MOUNTAIN: dict[str, Any] = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "rules": []}


def _back(**to: Any) -> dict[str, Any]:
    return {"kind": "moveCards", "bind": "returned", "cards": {"kind": "boundObjects", "binding": "exiled"},
            "to": {"kind": "battlefield", "player": OWNER, "tapped": False, **to}}


def _targets(candidates: dict[str, Any], least: int = 1) -> dict[str, Any]:
    return {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": least, "maximum": 1,
         "candidates": {"kind": "permanents", **candidates}}]}


def _spell(effects: list[Any], candidates: dict[str, Any]) -> dict[str, Any]:
    return {"name": "Blink", "typeLine": "Instant", "manaCost": "{W}", "rules": [
        {"kind": "spellAbility", "source": SELF, "declaration": _targets(candidates), "effects": effects}]}


def _at_end_step(*effects: Any) -> dict[str, Any]:
    return {"kind": "installDelayedStepTrigger", "step": "endStep", "controller": CONTROLLER,
            "captureBindings": ["exiled"], "effects": [_back(), *effects]}


def _ready(net: Any, **more: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Blink": 1, "hand:me": 1, "mana:me": 1, "mana:me:W": 1, "lib:me": 10, "lib:opponent": 10,
                    **{k.replace("__", ":"): v for k, v in more.items()}})
    return marking


def _to(net: Any, marking: dict[str, float], place: str) -> dict[str, float]:
    for _ in range(60):
        marking = net.settle(marking)
        if marking.get(place):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(place)


def test_a_creature_returned_at_the_next_end_step_is_away_until_then() -> None:
    blink = _spell([EXILE, _at_end_step()], {"where": CREATURE})
    net = build_petri_net([blink] * 10 + [CLERIC] * 10, [BEAR] * 20)
    assert not any(k.startswith(("delayed:", "edge:moves:exile")) for k in net.unclassified)
    marking = net.fire(_ready(net, tapped__me__Cleric=1, creatures__me=1, perms__me=1), "cast:me:Blink@Cleric@tapped:mine")
    marking = _to(net, marking, "phase:me:main2")
    assert not marking.get("creatures:me") and marking.get("exile:me") == 1
    marking = _to(net, marking, "phase:me:end")
    marking = net.settle(marking)
    assert marking.get("new:me:Cleric") == 1 and marking.get("creatures:me") == 1 and not marking.get("exile:me")
    assert marking.get("lifeGained:me") == 2  # its enter trigger
    assert not any(place.startswith("back:") and count for place, count in marking.items())


def test_their_creature_returns_under_their_control_and_a_token_never_does() -> None:
    maker = {"name": "Maker", "typeLine": "Sorcery", "manaCost": "{R}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "createTokens", "controller": CONTROLLER, "quantity": {"kind": "integer", "value": 1},
             "token": {"types": ["Creature"], "subtypes": ["Goblin"], "colors": ["Red"], "abilities": [],
                       "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}}]}]}
    blink = _spell([EXILE, _at_end_step()], {"where": CREATURE})
    net = build_petri_net([blink] * 20, [BEAR] * 10 + [maker] * 10)
    after = net.fire(_ready(net, bf__opponent__Bear=1, creatures__opponent=1, perms__opponent=1), "cast:me:Blink@Bear")
    after = net.settle(_to(net, after, "phase:me:end"))
    assert after.get("new:opponent:Bear") == 1 and after.get("creatures:opponent") == 1
    token = next(kind for side, kind in net.kinds if side == "opponent" and net.kinds[(side, kind)].get("token"))
    owed = [t for t in net.transitions.values() if t.id == f"cast:me:Blink@{token}"]
    assert owed and not any(p.startswith("back:") for t in owed for p, _ in t.outputs)


def test_the_source_grows_when_the_card_returns_under_its_controller() -> None:
    grown = {"kind": "conditionalEffect", "else": [],
             "condition": {"kind": "playersEqual", "right": CONTROLLER,
                           "left": {"kind": "controllerOf", "object": {"kind": "singleBoundObject", "binding": "returned"}}},
             "then": [{"kind": "putCounters", "counter": "+1/+1", "permanent": SELF,
                       "count": {"kind": "integer", "value": 1}}]}
    shepherd = {"name": "Shepherd", "typeLine": "Legendary Creature — Dog", "manaCost": "{1}{W}", "power": "2",
                "toughness": "2", "rules": [
                    {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "declaredAttacker", "object": SELF},
                     "declaration": _targets({"excludeSource": True, "where": {
                         "kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}}, 0),
                     "effects": [EXILE, {"kind": "conditionalEffect", "else": [],
                                         "condition": {"kind": "bindingNotEmpty", "binding": "exiled"},
                                         "then": [_at_end_step(grown)]}]}]}
    net = build_petri_net([shepherd] * 10 + [CLERIC] * 10, [BEAR] * 20)
    trigger = next(t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Shepherd" and t.side == "me")
    pending = next(p for p, _ in trigger.inputs if p.startswith("trig:"))
    board = {"bf:me:Shepherd": 1, "bf:me:Cleric": 1, "creatures:me": 2, "perms:me": 2, pending: 1,
             "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1}
    marking = {**_ready(net), **board}
    mine = next(t for t in net.enabled_transitions(marking) if t.provenance.get("target") == "Cleric")
    after = net.settle(_to(net, net.fire(marking, mine), "phase:me:end"))
    assert after.get("boost:me:Shepherd") == 1 and after.get("tough:me:Shepherd") == 1 and after.get("new:me:Cleric") == 1
    theirs = next(t for t in net.enabled_transitions(marking) if t.provenance.get("target") == "Bear")
    after = net.settle(_to(net, net.fire(marking, theirs), "phase:me:end"))
    assert after.get("new:opponent:Bear") == 1 and not after.get("boost:me:Shepherd")


def test_an_optional_flicker_returns_a_land_untapped() -> None:
    guardian = {"name": "Guardian", "typeLine": "Creature — Cat", "manaCost": "{W}", "power": "1", "toughness": "4",
                "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
                           "declaration": _targets({"excludeSource": True, "controller": CONTROLLER, "where": None}),
                           "effects": [{"kind": "optionalEffects", "player": CONTROLLER, "effects": [EXILE, _back()]}]}]}
    net = build_petri_net([guardian] * 10 + [CLERIC] * 5 + [MOUNTAIN] * 5, [BEAR] * 20)
    assert not any(k.startswith("edge:moves:exile") for k in net.unclassified)
    marking = _ready(net, tapped__me__Mountain=1, lands__me=1, perms__me=1)
    marking.update({"hand:me:Guardian": 1})
    cast = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.provenance.get("target") == "Mountain")
    after = net.settle(net.fire(marking, cast))
    assert after.get("bf:me:Mountain") == 1 and not after.get("tapped:me:Mountain")
    assert after.get("lands:me") == 1 and after.get("perms:me") == 2  # the land and the Guardian


def test_a_flicker_returns_the_creature_with_its_counter() -> None:
    blink = _spell([EXILE, _back(enterWithCounters=[{"counter": "+1/+1", "count": {"kind": "integer", "value": 1}}])],
                   {"where": CREATURE, "controller": CONTROLLER})
    net = build_petri_net([blink] * 10 + [CLERIC] * 10, [BEAR] * 20)
    after = net.settle(net.fire(_ready(net, bf__me__Cleric=1, creatures__me=1, perms__me=1), "cast:me:Blink@Cleric:mine"))
    assert after.get("new:me:Cleric") == 1 and after.get("boost:me:Cleric") == 1 and after.get("ctr:me:Cleric") == 1


def test_a_target_you_own_is_only_one_of_yours() -> None:
    blink = _spell([EXILE, _at_end_step()], {"where": CREATURE, "ownership": "owned"})
    net = build_petri_net([blink] * 10 + [CLERIC] * 10, [BEAR] * 20)
    aimed = {t.provenance.get("target") for t in net.transitions.values() if t.card == "Blink" and t.side == "me"}
    assert aimed - {None} == {"Cleric"}
