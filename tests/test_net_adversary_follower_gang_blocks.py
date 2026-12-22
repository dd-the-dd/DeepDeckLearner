"""The follower keeps the line when several creatures block one attacker: the net holds the first
in a pair and counts the others apart, the Engine lists them all under the attacker."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.net_adversary import _blocks, _joined_blocks, _same_blocks


def _creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}", "power": "2", "toughness": "2",
            "rules": []}


NET = build_petri_net([_creature("Wurm"), _creature("Ox")], [_creature("Bear"), _creature("Elk")])


def _declared(*blocks: str) -> dict[str, float]:
    """Two Wurms and an Ox attack two Bears and two Elks: the marking after `blocks`."""
    marking = initial_marking(NET, active="me", step="declareBlockers")
    marking.update({"atk:me:Wurm": 2, "atk:me:Ox": 1, "creatures:me": 3, "perms:me": 3, "bf:opponent:Bear": 2,
                    "bf:opponent:Elk": 2, "creatures:opponent": 4, "perms:opponent": 4})
    for block in blocks:
        assert NET.enabled(marking, NET.transitions[block]), block
        marking = NET.fire(marking, block)
    return marking


def _agree(marking: dict[str, float], *shown: tuple[str, tuple[str, ...]]) -> bool:
    return _same_blocks(_blocks(NET, marking), _joined_blocks(NET, marking), Counter(shown))


WURM_BEAR, WURM_ELK = "block:me:Wurm:opponent:Bear", "block:me:Wurm:opponent:Elk"
OX_BEAR = "block:me:Ox:opponent:Bear"


@pytest.mark.parametrize("first, joins, shown", [
    (WURM_BEAR, WURM_BEAR, ("bear", "bear")),  # two alike
    (WURM_BEAR, WURM_ELK, ("bear", "elk")),
    (WURM_ELK, WURM_BEAR, ("bear", "elk")),  # whichever the net took first
])
def test_two_creatures_blocking_one_attacker_are_the_block_the_engine_shows(
        first: str, joins: str, shown: tuple[str, ...]) -> None:
    marking = _declared(first, f"{joins}#help")
    assert _agree(marking, ("wurm", shown))
    assert not _agree(marking, ("wurm", shown[:1]), ("wurm", shown[1:]))  # one on each Wurm
    assert not _agree(marking, ("ox", shown))
    assert not _agree(marking, ("wurm", shown[:1]), ("ox", shown[1:]))


def test_one_blocker_on_each_attacker_is_not_two_on_one() -> None:
    marking = _declared(WURM_BEAR, WURM_BEAR)
    assert _agree(marking, ("wurm", ("bear",)), ("wurm", ("bear",)))
    assert not _agree(marking, ("wurm", ("bear", "bear")))
    marking = _declared(WURM_BEAR, OX_BEAR)
    assert _agree(marking, ("wurm", ("bear",)), ("ox", ("bear",)))
    assert not _agree(marking, ("wurm", ("bear", "bear")))


def test_a_blocker_that_has_left_combat_keeps_the_block() -> None:
    marking = _declared(WURM_BEAR, f"{WURM_ELK}#help")
    assert _agree(marking, ("wurm", ("elk",))) and _agree(marking, ("wurm", ("bear",)))
    assert not _agree(marking, ("wurm", ("elk", "elk")))


def test_no_block_on_either_side_is_not_compared() -> None:
    assert _agree(_declared(), ("wurm", ("bear",))) and _agree(_declared(WURM_BEAR))
