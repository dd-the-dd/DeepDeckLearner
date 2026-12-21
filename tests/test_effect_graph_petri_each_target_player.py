"""{T}, sacrifice two other creatures: "any number of target players each lose 2 life and
sacrifice a creature; add {B}{B}; draw a card", from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGETS = {"kind": "chosenTargets", "id": "targetPlayer"}
PRIEST: dict[str, Any] = {
    "name": "Priest", "typeLine": "Creature — Human Cleric", "manaCost": "{B}", "power": "1", "toughness": "2",
    "rules": [{
        "kind": "activatedAbility", "source": SELF,
        "costs": [{"kind": "tap", "object": SELF},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "costPermanent:0"}},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "costPermanent:1"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseObjects", "id": "costPermanent", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 2}},
             "candidates": {"kind": "permanents", "controller": YOU, "excludeSource": True, "where": CREATURE}},
            {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 0, "maximum": {"kind": "countPlayers"},
             "candidates": {"kind": "players"}}]},
        "effects": [
            {"kind": "forEachPlayer", "bind": "p0", "players": TARGETS, "effects": [
                {"kind": "loseLife", "amount": {"kind": "integer", "value": 2}, "player": YOU,
                 "performer": {"kind": "boundValue", "id": "p0"}}]},
            {"kind": "forEachPlayer", "bind": "p1", "players": TARGETS, "effects": [
                {"kind": "sacrificePermanents", "count": {"kind": "integer", "value": 1}, "player": YOU, "where": CREATURE,
                 "performer": {"kind": "boundValue", "id": "p1"}}]},
            {"kind": "addMana", "mana": "{B}{B}", "player": YOU},
            {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def _setup() -> tuple[Any, dict[str, float]]:
    net = build_petri_net([PRIEST] * 10 + [BEAR] * 10, [WOLF] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Priest": 1, "bf:me:Bear": 3, "creatures:me": 4, "perms:me": 4,
                    "bf:opponent:Wolf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    return net, marking


def _move(net: Any, prefix: str) -> str:
    return next(t for t in net.transitions if t.startswith(prefix) and t.endswith("~Bear~Bear"))


def test_the_opponent_aimed_at_loses_life_and_a_creature_the_cost_two_of_mine() -> None:
    net, marking = _setup()
    fired = net.fire(marking, _move(net, "act:me:Priest:0@opponent"))
    assert fired["edict:opponent"] == 1  # the opponent's choice: theirs to make
    after = net.settle(net.fire(net.settle(fired), "edict:opponent:Wolf"))
    assert after["bf:me:Bear"] == 1 and after["creatures:me"] == 2 and after["tapped:me:Priest"] == 1
    assert after["lifeLost:opponent"] == 2 and not after.get("lifeLost:me")
    assert not after.get("bf:opponent:Wolf") and not after.get("creatures:opponent") and not after.get("edict:opponent")
    assert after["mana:me:B"] == 2 and after["drawReq:me"] == 1


def test_aimed_at_both_each_loses_and_sacrifices() -> None:
    net, marking = _setup()
    after = net.settle(net.fire(marking, _move(net, "act:me:Priest:0@each~me:Bear")))
    after = net.settle(net.fire(after, "edict:opponent:Wolf"))
    assert not after.get("bf:me:Bear") and after["creatures:me"] == 1 and after["perms:me"] == 1
    assert after["lifeLost:opponent"] == 2 and after["lifeLost:me"] == 2 and not after.get("creatures:opponent")


def test_a_player_with_no_creature_sacrifices_none() -> None:
    net, marking = _setup()
    marking.update({"bf:opponent:Wolf": 0, "creatures:opponent": 0, "perms:opponent": 0})
    after = net.settle(net.fire(marking, _move(net, "act:me:Priest:0@opponent")))
    assert after["lifeLost:opponent"] == 2 and not after.get("edict:opponent")
    assert not any(t.startswith("act:me:Priest:0@self") for t in net.transitions)  # aiming only at itself: left out
