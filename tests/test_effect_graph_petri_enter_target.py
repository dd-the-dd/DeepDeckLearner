"""A permanent whose enter trigger must have a target, cast while there is none (rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "enter_target_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS["Swamp"] = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}


def built(name: str, side: str) -> PetriNet:
    mine, theirs = [name, "Swamp"], ["Grizzly Bears", "Lotus Petal", "Swamp"]
    return build_petri_net(*([CARDS[n] for n in names for _ in range(4)] for names in ((mine, theirs) if side == "me" else (theirs, mine))))


def casts(net: PetriNet, name: str, side: str, **places: float) -> set[str]:
    """What the casts of `name` target now: "" for one with no target."""
    marking = net.settle(initial_marking(net, active=side, step="main1", life=20) | {f"hand:{side}": 1, f"hand:{side}:{name}": 1,
                         f"mana:{side}": 20, **{f"mana:{side}:{c}": 4 for c in "WUBRG"}} | places)
    return {str(t.provenance.get("target") or "") for t in net.enabled_transitions(marking)
            if t.kind == "cast" and t.card == name and t.side == side}


SEATS = pytest.mark.parametrize(("side", "foe"), [("me", "opponent"), ("opponent", "me")])


@SEATS
@pytest.mark.parametrize(("name", "target"), [("Portable Hole", "Lotus Petal"), ("Nowhere to Run", "Grizzly Bears")])
def test_it_is_cast_with_nothing_to_target_and_must_target_what_is_there(name: str, target: str, side: str, foe: str) -> None:
    net = built(name, side)
    assert casts(net, name, side) == {""}
    there = {f"bf:{foe}:{target}": 1.0, f"perms:{foe}": 1.0, f"{'creatures' if target == 'Grizzly Bears' else 'artifacts'}:{foe}": 1.0}
    assert casts(net, name, side, **there) == {target}


@SEATS
def test_the_permanent_enters_and_nothing_else_happens(side: str, foe: str) -> None:
    name = "Portable Hole"
    net = built(name, side)
    marking = net.settle(initial_marking(net, active=side, step="main1", life=20)
                         | {f"hand:{side}": 1, f"hand:{side}:{name}": 1, f"mana:{side}": 1, f"mana:{side}:W": 1})
    cast = next(t for t in net.enabled_transitions(marking) if t.card == name and t.side == side)
    after = net.settle(net.fire(marking, cast))
    assert after[f"bf:{side}:{name}"] == 1 and after[f"perms:{side}"] == marking.get(f"perms:{side}", 0) + 1
    assert not any(v for p, v in after.items() if p.startswith(("exile:", f"gy:{foe}")))


@SEATS
def test_another_permanent_of_its_controller_s_is_a_target_too(side: str, foe: str) -> None:
    net = built("Flickerwisp", side)
    assert casts(net, "Flickerwisp", side) == {""}
    assert "" not in casts(net, "Flickerwisp", side, **{f"bf:{side}:Swamp": 1.0, f"lands:{side}": 1.0, f"perms:{side}": 1.0})
    second = {f"bf:{side}:Flickerwisp": 1.0, f"creatures:{side}": 1.0, f"perms:{side}": 1.0}
    assert "" not in casts(net, "Flickerwisp", side, **second)


@SEATS
def test_a_permanent_already_tapped_may_be_the_one_tapped(side: str, foe: str) -> None:
    net = built("Floodpits Drowner", side)
    tapped = {f"tapped:{foe}:Grizzly Bears": 1.0, f"creatures:{foe}": 1.0, f"perms:{foe}": 1.0}
    assert "" in casts(net, "Floodpits Drowner", side) and "" in casts(net, "Floodpits Drowner", side, **tapped)
    ready = {f"bf:{foe}:Grizzly Bears": 1.0, f"creatures:{foe}": 1.0, f"perms:{foe}": 1.0}
    assert casts(net, "Floodpits Drowner", side, **ready) == {"Grizzly Bears"}
    assert "" in casts(built("Skateboard", side), "Skateboard", side, **ready)  # it may tap itself


def test_a_permanent_that_is_its_own_target_is_reported() -> None:
    assert built("Extinguisher Battleship", "me").unclassified["target:itself"]
    assert not built("Portable Hole", "me").unclassified["target:itself"]
