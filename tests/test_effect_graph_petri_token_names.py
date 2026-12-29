"""The tokens of a position, as the Engine names them, are the kinds the net knows (Orcish Bowmasters' Army; rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "token_names_ir.json").read_text(encoding="utf-8"))["cards"]
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [c for c in CARDS.values() for _ in range(4)]
    return build_petri_net(deck, deck)


def read(net: PetriNet, side: str, name: str, type_line: str, body: int, counters: int, grave: tuple[str, ...] = ()) -> dict[str, float]:
    token = {"instanceId": "t:1", "owner": side, "controller": side, "counters": {"+1/+1": counters} if counters else {},
             "definition": {"name": name, "typeLine": type_line, "isToken": True, "power": str(body), "toughness": str(body)}}
    empty = {"life": 20, "hand": [], "library": [], "battlefield": [], "exile": [], "graveyard": []}
    players = [{**empty, "id": q, **({"battlefield": [token], "graveyard": [
        {"instanceId": f"g:{n}", "owner": side, "definition": {k: CARDS[c][k] for k in ("name", "typeLine", "manaCost")}}
        for n, c in enumerate(grave)]} if q == side else {})} for q in ("me", "opponent")]
    return net.settle(marking_from_decision(net, {"playerId": "me", "observation": {
        "turnNumber": 4, "activePlayer": 0 if side == "me" else 1, "step": "precombatMain", "stack": [], "players": players, "events": []}}))


def toughness(net: PetriNet, marking: dict[str, float], side: str) -> float:
    return net.kinds[(side, "Orc Army Token")]["toughness"] + marking.get(f"tough:{side}:Orc Army Token", 0)


@SIDES
def test_an_army_without_counters_dies(net: PetriNet, side: str) -> None:
    assert not read(net, side, "Orc Army Token", "Creature - Orc Army", 0, 0).get(f"creatures:{side}")


@SIDES
@pytest.mark.parametrize("times", [1, 2, 3])
def test_the_net_makes_the_army_a_position_shows(net: PetriNet, side: str, times: int) -> None:
    marking = net.settle({**initial_marking(net, active=side, step="main1", life=20), f"amassReq:{side}:Orc Army Token": float(times)})
    shown = read(net, side, "Orc Army Token", "Creature - Orc Army", 0, times)
    for place in ("boost", "tough", "ctr"):
        assert marking.get(f"{place}:{side}:Orc Army Token", 0) == shown.get(f"{place}:{side}:Orc Army Token", 0)
    assert toughness(net, marking, side) == times and marking[f"creatures:{side}"] == 1


@SIDES
@pytest.mark.parametrize("counters", [1, 2, 5])
def test_the_army_is_the_kind_the_net_makes(net: PetriNet, side: str, counters: int) -> None:
    marking = read(net, side, "Orc Army Token", "Creature - Orc Army", 0, counters)
    held = [p for p, v in marking.items() if v and p.startswith((f"bf:{side}:", f"new:{side}:"))]
    assert len(held) == 1 and "Orc Army Token" in held[0]
    assert not any("unlisted" in p for p in held) and marking[f"creatures:{side}"] == 1
    assert toughness(net, marking, side) == counters


@SIDES
def test_a_token_named_without_the_word_is_still_read(net: PetriNet, side: str) -> None:
    marking = read(net, side, "Eldrazi Spawn Token", "Creature - Eldrazi Spawn", 0, 0)
    assert any(marking.get(f"{zone}:{side}:Eldrazi Spawn") for zone in ("bf", "new"))


@SIDES
def test_the_army_pays_for_a_flashback(net: PetriNet, side: str) -> None:
    marking = read(net, side, "Orc Army Token", "Creature - Orc Army", 0, 1, grave=("Cabal Therapy",))
    casts = [t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.side == side and "@flashback" in t.id]
    assert casts
    after = net.fire(marking, casts[0])
    assert not after.get(f"creatures:{side}") and not any(v and "Orc Army" in p and not p.startswith(("boost", "tough", "ctr")) for p, v in after.items())


@SIDES
@pytest.mark.parametrize(("size", "again"), [(1, 0), (2, 0), (2, 3)])
def test_a_bent_land_is_as_tough_as_its_counters(side: str, size: int, again: int) -> None:
    forest = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
    net = build_petri_net(deck := [CARDS["Badgermole Cub"], forest] * 4, deck)
    marking = {**initial_marking(net, active=side, step="main1", life=20), f"bf:{side}:Forest": 1.0, f"lands:{side}": 1.0, f"perms:{side}": 1.0}
    for n in filter(None, (size, again)):
        marking = net.settle({**marking, f"earthReq:{side}": 1.0, f"earthSize:{side}": float(n)})
        moves = [t for t in net.enabled_transitions(marking) if t.id.startswith(f"earthbend:{side}:") and t.side == side]
        marking = net.settle(net.fire(marking, moves[0]) if moves else marking)
    bent = f"{side}:Forest+earth"
    assert marking[f"bf:{bent}"] == 1 and marking[f"boost:{bent}"] == size + again
    assert net.kinds[(side, "Forest+earth")]["toughness"] + marking.get(f"tough:{bent}", 0) == size + again
