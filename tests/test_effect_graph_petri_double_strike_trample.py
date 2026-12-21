"""A double-strike trampler over several blockers (CR 702.4, 702.19c, 510.1c): lethal damage counts
the damage already marked, each damage step assigns its own strike, and damage to each creature
lands on every creature of a kind (CR 120.3)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}


def creature(name: str, power: int, toughness: int, *keywords: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness),
            "rules": [{"kind": "keywordAbility", "ability": {"kind": k}, "source": SELF} for k in keywords]}


STRIKER = creature("Striker", 6, 6, "doubleStrike", "trample")
WALL = creature("Wall", 1, 2)
PING: dict[str, Any] = {  # 1 damage to each creature
    "name": "Ping", "typeLine": "Sorcery", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "dealDamage", "source": SELF, "amount": {"kind": "integer", "value": 1},
         "recipient": {"kind": "eachPermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}]}


def board(net: Any, walls: int, step: str) -> dict[str, float]:
    marking = initial_marking(net, active="me", step=step)
    marking.update({"bf:me:Striker": 1, "creatures:me": 1, "perms:me": 1, "attacks:me": 1,
                    "bf:opponent:Wall": walls, "creatures:opponent": walls, "perms:opponent": walls})
    return marking


def to_step(net: Any, marking: dict[str, float], step: str) -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(f"phase:me:{step}"):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(step)


def double_block(net: Any, marking: dict[str, float]) -> dict[str, float]:
    """The Striker attacks; both Walls block it, each assigned lethal damage."""
    marking = to_step(net, marking, "declareAttackers")
    marking = to_step(net, net.fire(marking, "attack:me:Striker"), "declareBlockers")
    for move in ("block:me:Striker:opponent:Wall", "block:me:Striker:opponent:Wall#help",
                 "assign:me:Striker:opponent:Wall:lethal", "assign:me:Striker:opponent:Wall:lethal"):
        marking = net.fire(marking, move)
    return marking


def test_the_second_strike_goes_over_the_blockers_the_first_killed() -> None:
    net = build_petri_net([STRIKER], [WALL])
    marking = board(net, 2, "declareAttackers")
    marking["dmgEach:opponent:Wall"] = 1  # each Wall already took 1 damage
    marking = double_block(net, marking)
    first = net.settle(to_step(net, marking, "firstStrikeDamage"))
    assert first.get("gy:opponent:Wall") == 2 and not first.get("blocking:opponent:Wall")
    assert first.get("lifeLost:opponent") == 6 - 1 - 1  # lethal is 1 for each: the rest tramples over
    second = net.settle(to_step(net, first, "combatDamage"))
    assert second.get("lifeLost:opponent") == 4 + 6  # the second strike all to the player


def test_damage_on_one_blocker_of_a_kind_lowers_one_lethal_share() -> None:
    net = build_petri_net([STRIKER], [WALL])
    marking = board(net, 2, "declareAttackers")
    marking["dmg:opponent:Wall"] = 1  # one Wall already took 1 damage
    first = net.settle(to_step(net, double_block(net, marking), "firstStrikeDamage"))
    assert first.get("gy:opponent:Wall") == 2 and first.get("lifeLost:opponent") == 6 - 1 - 2
    assert net.settle(to_step(net, first, "combatDamage")).get("lifeLost:opponent") == 3 + 6


def test_damage_to_each_creature_marks_every_creature_of_a_kind() -> None:
    net = build_petri_net([STRIKER, PING], [WALL])
    marking = board(net, 2, "main1")
    marking.update({"hand:me": 1, "hand:me:Ping": 1, "mana:me": 1, "mana:me:R": 1})
    marking = net.settle(net.fire(marking, "cast:me:Ping"))
    assert marking.get("bf:opponent:Wall") == 2 and marking.get("dmgEach:opponent:Wall") == 1
    assert not marking.get("dmg:opponent:Wall")
    marking = double_block(net, marking)
    marking = net.settle(to_step(net, marking, "combatDamage"))
    assert marking.get("gy:opponent:Wall") == 2 and marking.get("lifeLost:opponent") == 10


def test_the_damage_the_engine_shows_on_each_creature_of_a_kind_is_read_on_each() -> None:
    net = build_petri_net([STRIKER], [WALL])

    def read(*damage: int) -> dict[str, float]:
        me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
              "battlefield": [{"definition": STRIKER, "instanceId": "s"}]}
        them = {"id": "p2", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
                "battlefield": [{"definition": WALL, "instanceId": f"w{i}", "damageMarked": marked}
                                for i, marked in enumerate(damage)]}
        return net.settle(marking_from_decision(net, {"playerId": "p1", "observation": {
            "players": [me, them], "activePlayer": 0, "step": "main1", "turnNumber": 3}}))

    both = read(1, 1)  # 1 on each: no Wall dies of their sum
    assert both.get("bf:opponent:Wall") == 2 and both.get("dmgEach:opponent:Wall") == 1
    assert not both.get("dmg:opponent:Wall")
    one = read(0, 1)  # 1 on one of them
    assert one.get("bf:opponent:Wall") == 2 and one.get("dmg:opponent:Wall") == 1
    assert not one.get("dmgEach:opponent:Wall")


def test_a_second_sweep_kills_every_creature_of_the_kind() -> None:
    net = build_petri_net([PING], [WALL])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Ping": 2, "mana:me": 2, "mana:me:R": 2,
                    "bf:opponent:Wall": 2, "creatures:opponent": 2, "perms:opponent": 2})
    marking = net.settle(net.fire(marking, "cast:me:Ping"))
    assert marking.get("bf:opponent:Wall") == 2
    marking = net.settle(net.fire(marking, "cast:me:Ping"))
    assert not marking.get("bf:opponent:Wall") and marking.get("gy:opponent:Wall") == 2
    assert not marking.get("dmgEach:opponent:Wall")


def test_targeted_damage_counts_the_damage_on_each_creature_of_the_kind() -> None:
    bolt: dict[str, Any] = {  # 1 damage to target creature
        "name": "Bolt", "typeLine": "Instant", "manaCost": "{R}",
        "rules": [{"kind": "spellAbility", "source": SELF,
                   "declaration": {"kind": "castingDeclaration", "decisions": [
                       {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                        "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
                   "effects": [{"kind": "dealDamage", "source": SELF, "amount": {"kind": "integer", "value": 1},
                                "recipient": {"id": "target", "kind": "chosenTarget"}}]}]}
    net = build_petri_net([bolt], [WALL])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bolt": 1, "mana:me": 1, "mana:me:R": 1,
                    "bf:opponent:Wall": 2, "creatures:opponent": 2, "perms:opponent": 2})

    def bolts(m: dict[str, float]) -> set[str]:
        return {t.id for t in net.enabled_transitions(m) if t.id.startswith("cast:me:Bolt@Wall")}

    assert bolts(marking) == {"cast:me:Bolt@Wall:marked"}  # a 1/2 survives 1 damage
    marking["dmgEach:opponent:Wall"] = 1  # each Wall already took 1 damage: 1 more is lethal
    assert bolts(marking) == {"cast:me:Bolt@Wall"}
    after = net.settle(net.fire(marking, "cast:me:Bolt@Wall"))
    assert after["bf:opponent:Wall"] == 1 and after["gy:opponent:Wall"] == 1
