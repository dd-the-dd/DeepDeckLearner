"""Infect and wither: damage to a player as poison, damage to a creature as lasting -1/-1 counters."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}


def _creature(name: str, power: int, toughness: int, *keywords: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Horror", "manaCost": "{2}", "power": str(power),
            "toughness": str(toughness),
            "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": k}} for k in keywords]}


BLIGHT = _creature("Blight", 2, 2, "infect")
WILTER = _creature("Wilter", 2, 2, "wither")
OGRE = _creature("Ogre", 3, 3)
FIEND: dict[str, Any] = {  # +X/+X where X is the poison counters your opponents have
    **_creature("Fiend", 2, 2),
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "modifyPowerToughness", "objects": SELF,
                              **{stat: {"kind": "countOpponentCounters", "counter": "poison",
                                        "player": {"kind": "controllerOf", "object": SELF}}
                                 for stat in ("power", "toughness")}}]}]}


def _pass(net: Any, marking: dict[str, float], until: str) -> dict[str, float]:
    for _ in range(40):
        if marking.get(until):
            return marking
        move = next(t for t in net.enabled_transitions(marking) if t.kind == "pass")
        marking = net.settle(net.fire(marking, move))
    raise AssertionError(f"never reached {until}")


def _combat(net: Any, mine: dict[str, float], theirs: dict[str, float], attacker: str,
            block: str | None) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({**mine, **theirs, "creatures:me": sum(mine.values()), "perms:me": sum(mine.values()),
                    "creatures:opponent": sum(theirs.values()), "perms:opponent": sum(theirs.values())})
    marking = _pass(net, net.settle(marking), "phase:me:declareAttackers")
    marking = net.fire(marking, f"attack:me:{attacker}")
    marking = _pass(net, marking, "phase:me:declareBlockers")
    if block:
        marking = net.fire(marking, block)
    return _pass(net, marking, "phase:me:main2")


def test_an_unblocked_infect_creature_gives_poison_not_life_loss() -> None:
    net = build_petri_net([BLIGHT] * 20, [OGRE] * 20)
    after = _combat(net, {"bf:me:Blight": 1}, {}, "Blight", None)
    assert after.get("poison:opponent") == 2 and not after.get("lifeLost:opponent")


def test_ten_poison_counters_lose() -> None:
    net = build_petri_net([BLIGHT] * 20, [OGRE] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking["poison:opponent"] = 10
    assert net.settle(marking).get("Lost:opponent") == 1


def test_infect_damage_to_a_blocker_is_lasting_minus_counters() -> None:
    net = build_petri_net([BLIGHT] * 20, [OGRE] * 20)
    after = _combat(net, {"bf:me:Blight": 1}, {"bf:opponent:Ogre": 1}, "Blight",
                    "block:me:Blight:opponent:Ogre")
    assert after.get("bf:opponent:Ogre") == 1  # a 3/3 with two -1/-1 counters lives
    assert after.get("mctr:opponent:Ogre") == 2 and after.get("tough:opponent:Ogre") == -2
    assert not after.get("dmg:opponent:Ogre")  # counters, not marked damage
    assert not after.get("poison:opponent")


def test_wither_hits_a_player_as_life_loss() -> None:
    net = build_petri_net([WILTER] * 20, [OGRE] * 20)
    after = _combat(net, {"bf:me:Wilter": 1}, {}, "Wilter", None)
    assert after.get("lifeLost:opponent") == 2 and not after.get("poison:opponent")


def test_minus_counters_cancel_plus_counters() -> None:
    net = build_petri_net([BLIGHT] * 20, [OGRE] * 20)
    after = _combat(net, {"bf:me:Blight": 1},
                    {"bf:opponent:Ogre": 1, "ctr:opponent:Ogre": 1, "boost:opponent:Ogre": 1,
                     "tough:opponent:Ogre": 1}, "Blight", "block:me:Blight:opponent:Ogre")
    # a 4/4 with one +1/+1 counter takes two -1/-1: one pair cancels, one -1/-1 is left (CR 704.5q)
    assert not after.get("ctr:opponent:Ogre") and after.get("mctr:opponent:Ogre") == 1
    assert after.get("tough:opponent:Ogre", 0) == -1


def test_a_creature_counting_the_opponents_poison_grows_with_it() -> None:
    net = build_petri_net([FIEND] * 20, [OGRE] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Fiend": 1, "creatures:me": 1, "perms:me": 1, "poison:opponent": 3})
    settled = net.settle(marking)
    assert settled.get("boost:me:Fiend") == 3 and settled.get("tough:me:Fiend") == 3


def test_an_opponents_kind_of_several_keeps_no_counters() -> None:
    # the counters are per kind: on one of two Ogres they would weaken the other, in my favour
    net = build_petri_net([BLIGHT] * 20, [OGRE] * 20)
    after = _combat(net, {"bf:me:Blight": 1}, {"bf:opponent:Ogre": 2}, "Blight",
                    "block:me:Blight:opponent:Ogre")
    assert after.get("bf:opponent:Ogre") == 2
    assert not after.get("mctr:opponent:Ogre") and not after.get("tough:opponent:Ogre")
    assert after.get("approxCounters") == 1


def test_my_kind_of_several_keeps_its_counters() -> None:
    # weakening all of mine only costs me proofs: the counters stay on the kind
    net = build_petri_net([OGRE] * 20, [BLIGHT] * 20)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:opponent:Blight": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "bf:me:Ogre": 2, "creatures:me": 2, "perms:me": 2})
    marking = _pass(net, net.settle(marking), "phase:opponent:declareAttackers")
    marking = net.fire(marking, "attack:opponent:Blight")
    marking = _pass(net, marking, "phase:opponent:declareBlockers")
    marking = net.fire(marking, "block:opponent:Blight:me:Ogre")
    after = _pass(net, marking, "phase:opponent:main2")
    assert after.get("mctr:me:Ogre") == 2 and not after.get("approxCounters")
