"""How a permanent enters (rules as compiled): with counters counted on the board, or as a copy of one of my creatures."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "entering_state_ir.json").read_text(encoding="utf-8"))["cards"]
SWAMP = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}
TROLL = "Golgari Grave-Troll"


def position(*mine: str, colors: str, **places: float) -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([*(CARDS[n] for n in mine for _ in range(4)), *[BEAR] * 4, *[SWAMP] * 12], [SWAMP] * 20)
    marking = initial_marking(net, active="me", step="main1", life=20) | {"mana:me": 9, **{f"mana:me:{c}": 9 for c in colors}}
    return net, {**marking, **{k.replace("__", ":").replace("_", " ").replace("~", "-"): v for k, v in places.items()}}


def cast(net: PetriNet, marking: dict[str, float], card: str, **said: str) -> dict[str, float]:
    move = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.card == card
                and all(t.provenance.get(k) == v for k, v in said.items()))
    return net.settle(net.fire(marking, move))


def test_a_counter_for_each_creature_card_in_my_graveyard() -> None:
    net, marking = position(TROLL, colors="BG", hand__me=1, gy__me=4, gy__me__Bear=3, gy__me__Swamp=1)
    after = cast(net, marking | {f"hand:me:{TROLL}": 1}, TROLL)
    assert after[f"new:me:{TROLL}"] == 1 and after[f"boost:me:{TROLL}"] == after[f"tough:me:{TROLL}"] == after[f"ctr:me:{TROLL}"] == 3


def test_none_there_and_it_dies() -> None:
    net, marking = position(TROLL, colors="BG", hand__me=1)
    after = cast(net, marking | {f"hand:me:{TROLL}": 1}, TROLL)
    assert after[f"gy:me:{TROLL}"] == 1 and not after.get("creatures:me")


def test_it_counts_itself_when_it_comes_from_the_graveyard() -> None:
    net, marking = position(TROLL, "Reanimate", colors="B", hand__me=1, hand__me__Reanimate=1, gy__me=2, gy__me__Bear=1)
    after = cast(net, marking | {f"gy:me:{TROLL}": 1}, "Reanimate", picks=TROLL)
    assert after[f"tough:me:{TROLL}"] == 2


def test_it_enters_as_a_copy_of_a_creature_of_mine() -> None:
    net, marking = position("Phantasmal Image", colors="U", hand__me=1, hand__me__Phantasmal_Image=1, bf__me__Bear=1,
                            creatures__me=1, perms__me=1)
    after = cast(net, marking, "Phantasmal Image", copies="Bear")
    assert after["new:me:Bear"] == 1 and after["creatures:me"] == 2
    assert net.unclassified["entersAsCopy:theirs"] and net.unclassified["entersAsCopy:except"]
