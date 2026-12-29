"""A permission to cast a card of the graveyard this turn (Emry, Jace, Telepath Unbound; rules as compiled)."""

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
    (Path(__file__).parent / "fixtures" / "graveyard_permission_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS["Island"] = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
DECK = [c for c in CARDS.values() for _ in range(4)]
EMRY, JACE = "Emry, Lurker of the Loch", "Jace, Telepath Unbound"
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net(DECK, DECK)


def start(net: PetriNet, side: str, graveyard: tuple[str, ...], step: str = "main1", mana: float = 9, **more: float) -> dict[str, float]:
    return net.settle(initial_marking(net, active=side, step=step, life=20) | {
        **{f"gy:{side}:{n}": float(graveyard.count(n)) for n in graveyard}, f"gy:{side}": float(len(graveyard)), f"mana:{side}": mana,
        f"mana:{side}:R": mana, f"bf:{side}:{EMRY}": 1.0, f"creatures:{side}": 1.0, f"perms:{side}": 1.0} | more)


def moves(net: PetriNet, marking: dict[str, float], kind: str) -> set[str]:
    return {t.id for t in net.enabled_transitions(marking) if t.kind == kind}


def fire(net: PetriNet, marking: dict[str, float], move: str) -> dict[str, float]:
    return net.settle(net.fire(marking, move))


@SIDES
def test_an_artifact_named_is_cast_at_its_cost(net: PetriNet, side: str) -> None:
    marking = start(net, side, ("Mox Ruby", "Sol Ring", "Lava Spike"))
    assert {m for m in moves(net, marking, "activate") if EMRY in m} == {f"act:{side}:{EMRY}:2>Mox Ruby", f"act:{side}:{EMRY}:2>Sol Ring"}
    assert not any("@permitted" in m for m in moves(net, marking, "cast"))
    after = fire(net, marking, f"act:{side}:{EMRY}:2>Sol Ring")
    assert {m for m in moves(net, after, "cast") if "@permitted" in m} == {f"cast:{side}:Sol Ring@permitted"}
    cast = fire(net, after, f"cast:{side}:Sol Ring@permitted")
    assert cast[f"bf:{side}:Sol Ring"] == 1 and cast[f"gy:{side}"] == 2 and cast[f"mana:{side}"] == 8 and cast[f"storm:{side}"] == 1
    assert not any("@permitted" in m for m in moves(net, cast, "cast"))


@SIDES
def test_no_artifact_no_activation(net: PetriNet, side: str) -> None:
    marking = start(net, side, ("Lava Spike",))
    assert not {m for m in moves(net, marking, "activate") if EMRY in m}


@SIDES
def test_at_the_timing_of_the_card_and_for_the_turn(net: PetriNet, side: str) -> None:
    marking = fire(net, start(net, side, ("Sol Ring",), step="upkeep"), f"act:{side}:{EMRY}:2>Sol Ring")
    assert not any("@permitted" in m for m in moves(net, marking, "cast"))
    last = start(net, side, ("Sol Ring",), step="cleanup", **{f"mayCast:{side}:Sol Ring": 1.0})
    assert not fire(net, last, f"pass:{side}:cleanup").get(f"mayCast:{side}:Sol Ring")


@SIDES
def test_with_jace_the_spell_is_exiled(net: PetriNet, side: str) -> None:
    other = "opponent" if side == "me" else "me"
    marking = start(net, side, ("Lightning Bolt", "Sol Ring"), **{
        f"bf:{side}:{JACE}": 1.0, f"loyalty:{side}:{JACE}": 5.0, f"once:{side}:{JACE}": 1.0, f"perms:{side}": 2.0})
    minus = {m for m in moves(net, marking, "activate") if ">" in m and JACE in m}
    assert minus and all(m.endswith(">Lightning Bolt") for m in minus)
    after = fire(net, marking, sorted(minus)[0])
    bolt = next(m for m in sorted(moves(net, after, "cast")) if "Lightning Bolt@flashback:granted" in m and any(
        p == f"lifeLost:{other}" for p, _ in net.transitions[m].outputs))
    assert fire(net, after, bolt)[f"exile:{side}"] == 1


@pytest.mark.parametrize(("turn", "more", "place"), [(4, {}, "mayCast:me:Sol Ring"), (5, {}, None),
                                                      (4, {"exileInsteadOfGraveyard": {"graveyard": "controller"}}, "flash:me:Lightning Bolt")])
def test_a_position_shows_the_permission(net: PetriNet, turn: int, more: dict[str, Any], place: str | None) -> None:
    card = "Lightning Bolt" if more else "Sol Ring"
    player = {"life": 20, "hand": [], "library": [], "battlefield": [], "exile": [], "graveyard": []}
    marking = marking_from_decision(net, {"playerId": "a", "observation": {
        "turnNumber": turn, "activePlayer": 0, "step": "precombatMain", "stack": [],
        "players": [{**player, "id": "a", "graveyard": [{"instanceId": "a:1", "definition": {"name": card}}]}, {**player, "id": "b"}],
        "permissions": [{"action": "cast", "cardInstanceId": "a:1", "expiresAfterTurn": 4, "normalCostsApply": True,
                         "normalTimingApplies": True, "playerId": "a", **more}]}})
    assert {p for p, v in marking.items() if v and p.startswith(("mayCast:", "flash:"))} == ({place} if place else set())
    assert not net.unclassified["edge:moves:graveyard->stack"]
