"""Permanents that leave the battlefield in one event, or in one check of the state-based actions,
set off their triggers and see each other leave (CR 603.10a). Read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
FOE = {"kind": "opponentsOf", "player": YOU}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
EACH = {"kind": "eachPermanent", "where": CREATURE}


def _integer(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _creature(name: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "types": ["Creature"], "manaCost": "{1}{G}", "power": "2",
            "toughness": "2", "rules": list(rules)}


def _dies(event: dict[str, Any], loss: int) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", **event},
            "effects": [{"kind": "loseLife", "amount": _integer(loss), "player": FOE}]}


def _spell(name: str, *effects: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{W}",
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects)}]}


BEAR = _creature("Bear")
RELIC = {**_creature("Relic", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "indestructible"}})}
EMBER = _creature("Ember", _dies({"object": SELF}, 2))  # when this dies, each opponent loses 2 life
MOURNER = _creature("Mourner", _dies({"where": CREATURE, "player": YOU, "excludeSource": True}, 1))  # another of yours: 1
DESTROY = _spell("Destroy", {"kind": "destroyPermanent", "permanent": EACH})
EXILE = _spell("Exile", {"kind": "exilePermanent", "permanent": EACH})
RETURN = _spell("Return", {"kind": "returnToOwnersHand", "object": EACH})
BURN = _spell("Burn", {"kind": "dealDamage", "amount": _integer(2), "recipient": EACH})
SHRINK = _spell("Shrink", {"kind": "modifyPowerToughness", "object": EACH, "power": _integer(-2),
                           "toughness": _integer(-2), "duration": {"kind": "untilEndOfCurrentTurn"}})


def _cast(spell: dict[str, Any]) -> tuple[Any, dict[str, float]]:
    """I cast the spell with a Bear; the opponent has an Ember, a tapped Mourner and a ready one."""
    net = build_petri_net([spell] * 10 + [BEAR] * 10, [EMBER] * 10 + [MOURNER] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, f"hand:me:{spell['name']}": 1, "mana:me": 1, "mana:me:W": 1, "bf:me:Bear": 1,
                    "perms:me": 1, "creatures:me": 1, "bf:opponent:Ember": 1, "bf:opponent:Mourner": 1,
                    "tapped:opponent:Mourner": 1, "perms:opponent": 3, "creatures:opponent": 3})
    after = net.settle(net.fire(marking, f"cast:me:{spell['name']}"))
    assert not any(v for p, v in after.items() if p.startswith(("dying:", "taken:")))
    return net, after


@pytest.mark.parametrize("spell", [DESTROY, BURN, SHRINK], ids=lambda s: str(s["name"]))
def test_creatures_that_die_together_each_set_off_their_triggers(spell: dict[str, Any]) -> None:
    _, after = _cast(spell)
    assert not after.get("perms:me") and not after.get("perms:opponent") and not after.get("creatures:opponent")
    assert after["gy:me:Bear"] == 1 and after["gy:opponent:Mourner"] == 2 and after["gy:opponent:Ember"] == 1
    assert after["creaturesDied:opponent"] == 3 and after["leftThisTurn:opponent"] == 3
    # Ember's 2; each Mourner sees Ember and the other Mourner die
    assert after["lifeLost:me"] == 2 + 2 * 2


@pytest.mark.parametrize("spell", [EXILE, RETURN], ids=lambda s: str(s["name"]))
def test_exile_each_and_return_each_reach_every_creature_and_none_dies(spell: dict[str, Any]) -> None:
    _, after = _cast(spell)
    assert not after.get("perms:me") and not after.get("perms:opponent")
    assert not after.get("lifeLost:me") and not after.get("creaturesDied:opponent") and not after.get("gy:opponent")
    if spell is EXILE:
        assert after["exile:me"] == 1 and after["exile:opponent"] == 3
    else:
        assert after["hand:me:Bear"] == 1 and after["hand:opponent:Mourner"] == 2 and after["hand:opponent"] == 3


def test_creatures_that_die_in_one_combat_see_each_other_die() -> None:
    net = build_petri_net([BEAR] * 10, [EMBER] * 10 + [MOURNER] * 10)
    marking = initial_marking(net, active="me", step="combatDamage")
    marking.update({"blocking:opponent:Ember": 1, "dmg:opponent:Ember": 2, "blocking:opponent:Mourner": 1,
                    "dmg:opponent:Mourner": 2, "perms:opponent": 2, "creatures:opponent": 2})
    after = net.settle(marking)
    assert after["gy:opponent"] == 2 and after["lifeLost:me"] == 2 + 1


def test_an_indestructible_creature_stays() -> None:
    net = build_petri_net([DESTROY] * 10 + [EXILE] * 10, [RELIC] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Destroy": 1, "hand:me:Exile": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:opponent:Relic": 1, "bf:opponent:Bear": 1, "perms:opponent": 2, "creatures:opponent": 2})
    after = net.settle(net.fire(marking, "cast:me:Destroy"))
    assert after["bf:opponent:Relic"] == 1 and after["perms:opponent"] == 1 and after["gy:opponent:Bear"] == 1
    after = net.settle(net.fire(marking, "cast:me:Exile"))
    assert not after.get("bf:opponent:Relic") and after["exile:opponent"] == 2


def test_a_blocked_attacker_with_no_toughness_dies() -> None:
    net = build_petri_net([BEAR] * 10, [SHRINK] * 10 + [EMBER] * 10)
    pair = next(p for p, held in net.pairs.items() if held == ("me", "Bear"))
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({pair: 1, "blockedKind:me:Bear": 1, "perms:me": 1, "creatures:me": 1, "toughEot:me:Bear": -2})
    after = net.settle(marking)
    assert after["gy:me:Bear"] == 1 and not after.get(pair) and not after.get("blockedKind:me:Bear")
