"""The opponent prevents "the next damage a source of your choice would deal to you this turn", unless
a player pays a price: which attacker they stop, when I pay, and what the net leaves unread. Invented
cards, hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_ward import read_ward, ward_marks

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ONE = {"kind": "payMana", "manaCost": "{1}"}
SHIELD = {"kind": "preventDamage", "amount": {"kind": "all"}, "nextTimeOnly": True, "combatOnly": False,
          "duration": {"kind": "untilEndOfCurrentTurn"}, "recipient": YOU, "sourceChoice": {"where": None}}
OFFER = {"kind": "offerAction", "action": {"kind": "payCost", "cost": ONE, "player": YOU},
         "players": {"kind": "eachPlayer"}, "onDeclined": [SHIELD]}
PLAIN = "ward:opponent:Wurm"


def _creature(name: str, power: int, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power), "toughness": "5",
            "rules": list(rules)}


def _warder(effect: dict[str, Any]) -> dict[str, Any]:
    """An enchantment with "{1}: <effect>"."""
    return {"name": "Warder", "typeLine": "Enchantment", "manaCost": "{1}", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": [ONE], "effects": [effect]}]}


WURM, OX = _creature("Wurm", 5), _creature("Ox", 5)
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
BOLT: dict[str, Any] = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}


def _prove(mine: list[str], *, life: int, theirs: int, lands: int = 0, effect: dict[str, Any] = OFFER,
           bolt: bool = False) -> Any:
    """My attackers against `life`, with `theirs` lands to use the ward and `lands` of mine."""
    net = build_petri_net([WURM, WURM, OX, BOLT, MOUNTAIN], [_warder(effect), MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Warder": 1, "perms:opponent": 1 + theirs,
                    "startLife:opponent": life, "bf:opponent:Mountain": theirs, "lands:opponent": theirs,
                    "bf:me:Mountain": lands, "lands:me": lands})
    if bolt:
        marking.update({"hand:me:Bolt": 1, "hand:me": 1})
    return AndOrSearch(net, "me").prove(marking, max_nodes=4000, max_seconds=20)


@pytest.mark.parametrize("effect", [OFFER, SHIELD])
def test_a_ward_stops_one_attacker(effect: dict[str, Any]) -> None:
    assert _prove(["Wurm"], life=5, theirs=0, effect=effect).verified is True  # no mana for the ward
    assert _prove(["Wurm"], life=5, theirs=1, effect=effect).status == "unproven"
    assert _prove(["Wurm", "Ox"], life=5, theirs=1, effect=effect).verified is True  # the other one hits
    assert _prove(["Wurm", "Wurm"], life=5, theirs=1, effect=effect).verified is True
    assert _prove(["Wurm", "Ox"], life=10, theirs=1, effect=effect).status == "unproven"
    assert _prove(["Wurm", "Ox"], life=5, theirs=2, effect=effect).status == "unproven"  # one ward each


def test_i_pay_the_price_to_stop_it() -> None:
    result = _prove(["Wurm"], life=5, theirs=1, lands=1)
    assert result.status == "proven" and result.verified is True
    assert _prove(["Wurm"], life=5, theirs=2, lands=1).status == "unproven"  # they ask twice
    # a ward no one may pay for
    assert _prove(["Wurm"], life=5, theirs=1, lands=1, effect=SHIELD).status == "unproven"


def test_damage_outside_combat_is_left_unread_while_they_can_use_the_ward() -> None:
    result = _prove([], life=3, theirs=1, lands=1, bolt=True)
    assert result.status == "unproven" and result.disproofs["approxUnreadPreventDamage"] >= 1
    assert _prove([], life=3, theirs=0, lands=1, bolt=True).verified is True


def test_only_the_wards_the_net_models_are_read() -> None:
    rule = {"kind": "activatedAbility", "costs": [ONE]}
    assert read_ward({**rule, "effects": [OFFER]}) is not None
    for changed in ({"amount": {"kind": "integer", "value": 2}}, {"nextTimeOnly": False}, {"recipient": SELF},
                    {"sourceChoice": {"where": {"kind": "colorContains", "value": "R"}}}):
        assert read_ward({**rule, "effects": [{**SHIELD, **changed}]}) is None


def test_the_shields_of_the_engine_are_read() -> None:
    net = build_petri_net([WURM, OX], [_warder(OFFER), WURM])
    placed = {"w": ("me", "Wurm"), "t": ("opponent", "Wurm")}
    shield = {"kind": "damagePreventionShield", "remaining": None, "recipient": {"playerId": "p2"},
              "sourcePermanentId": "w", "nextTimeOnly": True}
    unread = "approxUnreadPreventDamage"
    for changed, mark in (({}, PLAIN), ({"spent": True}, None), ({"recipient": {"playerId": "p1"}}, None),
                          ({"sourcePermanentId": "t"}, None), ({"sourcePermanentId": None}, unread),
                          ({"nextTimeOnly": False}, unread)):
        assert ward_marks(net, {**shield, **changed}, placed, "p1") == mark, changed
