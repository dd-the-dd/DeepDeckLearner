"""Damage to each creature without flying, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
HAWK: dict[str, Any] = {"name": "Hawk", "typeLine": "Creature — Bird", "manaCost": "{W}", "power": "1",
                        "toughness": "1", "rules": [{"kind": "keywordAbility", "ability": {"kind": "flying"}}]}
SWEEPER: dict[str, Any] = {  # 2 damage to each creature without flying
    "name": "Sweeper", "typeLine": "Sorcery", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "dealDamage", "source": SELF, "amount": {"kind": "integer", "value": 2},
         "recipient": {"kind": "eachPermanent", "where": {"kind": "and", "operands": [
             {"kind": "cardTypeContains", "value": "Creature"},
             {"kind": "not", "operand": {"kind": "hasKeyword", "value": "flying"}}]}}}]}]}


def _cast(marking: dict[str, float]) -> dict[str, float]:
    net = build_petri_net([SWEEPER] * 10 + [WOLF] * 10, [BEAR] * 10 + [HAWK] * 10)
    start = initial_marking(net, active="me", step="main1")
    start.update({"hand:me": 1, "hand:me:Sweeper": 1, "mana:me": 1, "mana:me:R": 1, **marking})
    return net.settle(net.fire(start, "cast:me:Sweeper"))


def test_each_creature_without_flying_takes_the_damage() -> None:
    after = _cast({"bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1, "bf:opponent:Bear": 1,
                   "tapped:opponent:Bear": 1, "bf:opponent:Hawk": 1, "creatures:opponent": 3, "perms:opponent": 3})
    assert not after.get("bf:opponent:Bear") and not after.get("tapped:opponent:Bear")
    assert after["gy:opponent:Bear"] == 2 and after["bf:opponent:Hawk"] == 1  # the flyer is spared
    assert after["bf:me:Wolf"] == 1 and after["dmgEach:me:Wolf"] == 2  # it survives, the damage marked
    assert not any(p.startswith("swept:") for p in after)


def test_damage_already_marked_makes_it_lethal() -> None:
    after = _cast({"bf:me:Wolf": 1, "dmg:me:Wolf": 1, "creatures:me": 1, "perms:me": 1})
    assert not after.get("bf:me:Wolf") and after["gy:me:Wolf"] == 1 and not after.get("dmg:me:Wolf")


def test_damage_marked_with_no_sweep_pending_kills_nothing() -> None:
    net = build_petri_net([SWEEPER] * 10 + [WOLF] * 10, [BEAR] * 20)
    start = initial_marking(net, active="me", step="main1")
    start.update({"bf:me:Wolf": 2, "dmg:me:Wolf": 4, "creatures:me": 2, "perms:me": 2})  # 2 on each
    assert net.settle(start)["bf:me:Wolf"] == 2


TOLL: dict[str, Any] = {  # when this dies, each player loses 4 life
    "name": "Toll", "typeLine": "Creature — Spirit", "manaCost": "{3}{B}", "power": "4", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
               "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 4},
                            "player": {"kind": "eachPlayer"}}]}]}


def test_an_opponent_trigger_with_no_choice_resolves_on_its_own() -> None:
    net = build_petri_net([SWEEPER] * 10 + [WOLF] * 10, [TOLL] * 20)
    assert net.transitions["trigger:opponent:Toll:0"].urgent
    start = initial_marking(net, active="me", step="main1")
    start.update({"hand:me": 1, "hand:me:Sweeper": 1, "mana:me": 1, "mana:me:R": 1, "bf:opponent:Toll": 1,
                  "creatures:opponent": 1, "perms:opponent": 1, "lifeLost:me": 16, "lifeLost:opponent": 16})
    after = net.settle(net.fire(start, "cast:me:Sweeper"))
    assert after["lifeLost:me"] >= 20 and after["lifeLost:opponent"] >= 20  # both at 0: the Toll is paid
    assert not after.get("Victory:me")  # a draw is no win


PING: dict[str, Any] = {  # 1 damage to each creature, at instant speed
    "name": "Ping", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "dealDamage", "source": SELF, "amount": {"kind": "integer", "value": 1},
         "recipient": {"kind": "eachPermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}]}


def test_a_blocked_attacker_takes_the_damage_in_its_pair() -> None:
    net = build_petri_net([PING] * 10 + [WOLF] * 10, [BEAR] * 20)
    start = initial_marking(net, active="me", step="declareBlockers")
    pair = "pair:me:Wolf:opponent:Bear"
    assert net.pairs[pair] == ("me", "Wolf")
    start.update({"hand:me": 1, "hand:me:Ping": 1, "mana:me": 1, "mana:me:R": 1, pair: 1, "blockedKind:me:Wolf": 1,
                  "dmg:me:Wolf": 2, "blocking:opponent:Bear": 1, "creatures:me": 1, "perms:me": 1,
                  "creatures:opponent": 1, "perms:opponent": 1})
    after = net.settle(net.fire(start, "cast:me:Ping"))
    assert not after.get(pair) and after["gy:me:Wolf"] == 1  # 2 marked + 1: the 3/3 dies blocked
    assert not after.get("blockedKind:me:Wolf") and not after.get("dmg:me:Wolf")
    # the 2/2 survives: the damage is marked on each creature of its kind (`dmgEach`)
    assert after["blocking:opponent:Bear"] == 1 and after["dmgEach:opponent:Bear"] == 1
    assert not any(p.startswith("swept:") and v for p, v in after.items())
