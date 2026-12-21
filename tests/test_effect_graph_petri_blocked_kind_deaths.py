"""Blocked attackers of one kind dying, read from hand-built Engine IR: the last one to die takes all
the damage left on the kind, so none stays on an unblocked fellow; a token no deck makes dies to
nowhere (CR 111.7)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    UNKNOWN_TOKEN,
    build_petri_net,
    initial_marking,
    marking_from_decision,
)


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{G}", "power": str(power),
            "toughness": str(toughness), "rules": []}


BEAR, OGRE, RAT = creature("Bear", 2, 2), creature("Ogre", 6, 6), creature("Rat", 2, 1)


def _combat(net: Any, marking: dict[str, float], blocks: list[str]) -> dict[str, float]:
    for block in blocks:
        marking = net.settle(net.fire(marking, block))
    for step in ("declareBlockers", "combatDamage"):  # no first strike: no first-strike step
        marking = net.settle(net.fire(marking, f"pass:me:{step}"))
    return marking


def test_the_last_blocked_attacker_of_a_kind_takes_the_damage_left() -> None:
    net = build_petri_net([BEAR] * 20, [OGRE] * 10 + [RAT] * 10)
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({"atk:me:Bear": 3, "creatures:me": 3, "perms:me": 3,
                    "bf:opponent:Ogre": 1, "bf:opponent:Rat": 1, "creatures:opponent": 2, "perms:opponent": 2})
    after = _combat(net, marking, ["block:me:Bear:opponent:Ogre", "block:me:Bear:opponent:Rat"])
    assert after["gy:me:Bear"] == 2 and after["done:me:Bear"] == 1  # two blocked Bears die, one hits
    assert after.get("dmg:me:Bear", 0) == 0  # 6 + 2 marked, all gone with the two that died


def test_a_token_no_deck_makes_is_its_own_kind_and_dies_to_nowhere() -> None:
    net = build_petri_net([BEAR] * 20, [RAT] * 20)
    token = {"instanceId": "t1", "owner": "p1", "controller": "p1", "tapped": False,
             "definition": {"name": "Spirit", "typeLine": "Token Creature — Spirit", "power": "1", "toughness": "1"}}
    card = {"instanceId": "c1", "owner": "p1", "controller": "p1", "tapped": False,
            "definition": {"name": "Stranger", "typeLine": "Creature — Human", "power": "1", "toughness": "1"}}
    observation = {"step": "precombatMain", "activePlayerId": "p1", "priorityPlayerId": "p1", "players": [
        {"id": "p1", "life": 20, "battlefield": [token, card], "hand": [], "graveyard": [], "exile": [], "libraryCount": 10},
        {"id": "p2", "life": 20, "battlefield": [], "hand": [], "graveyard": [], "exile": [], "libraryCount": 10}]}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get(f"bf:me:{UNKNOWN_TOKEN}") == 1 and marking.get("bf:me:unlisted") == 1
    assert net.kinds[("me", UNKNOWN_TOKEN)]["token"] and not net.kinds[("me", "unlisted")]["token"]
