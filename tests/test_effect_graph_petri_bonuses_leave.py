"""A creature that leaves the battlefield and comes back is a new object: the net's bonuses of its
kind leave with the last creature of it."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "target"}
ONE = {"kind": "integer", "value": 1}


def _spell(name: str, *effects: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{G}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": list(effects),
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]}}]}


GROW = _spell("Grow", {"kind": "putCounters", "counter": "+1/+1", "count": ONE, "permanent": TARGET})
SLAY = _spell("Slay", {"kind": "destroyPermanent", "permanent": TARGET})
OGRE = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{G}", "power": "2", "toughness": "2", "rules": []}
BEAR = {**OGRE, "name": "Bear", "typeLine": "Creature — Bear", "rules": [{  # {G}: this gets +3/+3 until end of turn
    "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{G}"}],
    "effects": [{"kind": "modifyPowerToughness", "object": SELF, "power": {"kind": "integer", "value": 3},
                 "toughness": {"kind": "integer", "value": 3}, "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}
EOT = {"boostEot:me:Bear": 3.0, "toughEot:me:Bear": 3.0}


def _played(*moves: str, bears: int = 1, **places: float) -> dict[str, float]:
    net = build_petri_net([c for c in (GROW, SLAY, BEAR) for _ in range(4)], [OGRE] * 4)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": bears, "creatures:me": bears, "perms:me": bears, "hand:me": 2, "hand:me:Grow": 1,
                    "hand:me:Slay": 1, "mana:me": 2, "mana:me:G": 2, **places})
    for card in moves:
        move = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == card and t.side == "me"
                    and any(p.endswith(":me:Bear") for p, _ in (*t.inputs, *t.outputs)) and net.enabled(marking, t))
        marking = net.settle(net.fire(marking, move))
    return marking


def test_counters_and_temporary_bonuses_leave_with_the_last_creature() -> None:
    grown = _played("Grow", **EOT)
    assert grown["ctr:me:Bear"] == grown["boost:me:Bear"] == grown["tough:me:Bear"] == 1 and grown["boostEot:me:Bear"] == 3
    gone = _played("Grow", "Slay", **EOT)
    assert gone["gy:me:Bear"] == 1
    assert not any(gone.get(f"{zone}:me:Bear") for zone in ("ctr", "boost", "tough", "boostEot", "toughEot"))


def test_they_stay_while_another_creature_of_the_kind_is_there() -> None:
    left = _played("Grow", "Slay", bears=2, **EOT)
    assert left["ctr:me:Bear"] == 1 and left["boost:me:Bear"] == 1 and left["boostEot:me:Bear"] == 3


def test_a_bonus_that_is_no_counter_stays() -> None:
    gone = _played("Grow", "Slay", **{"boost:me:Bear": 2.0, "tough:me:Bear": 2.0})
    assert gone["boost:me:Bear"] == gone["tough:me:Bear"] == 2 and not gone.get("ctr:me:Bear")
