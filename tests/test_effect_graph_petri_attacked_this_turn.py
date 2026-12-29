"""An ability its source may use only if it attacked this turn (boast), from compiled rules: closed before the attack and
from the next turn on, open once one of the card attacked; and read from the attacks the Engine lists."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import (
    PetriNet,
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

NAME = "Broadside Bombardiers"
CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "attacked_this_turn_ir.json").read_text(encoding="utf-8"))["cards"]
CARD, PIT = CARDS[NAME], CARDS["Cabal Pit"]
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{G}", "power": "2", "toughness": "2", "rules": []}
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net([CARD, BEAR] * 4, [CARD, BEAR] * 4)


def boasts(net: PetriNet, marking: dict[str, float], side: str) -> bool:
    return any(t.kind == "activate" and t.side == side and t.card == NAME for t in net.enabled_transitions(marking))


def until(net: PetriNet, marking: dict[str, float], phase: str) -> dict[str, float]:
    for _ in range(60):
        if marking.get(f"phase:{phase}"):
            return marking
        moves = net.enabled_transitions(marking)
        marking = net.settle(net.fire(marking, next((t for t in moves if t.kind == "draw"), None)
                                      or next(t for t in moves if t.kind == "pass")))
    raise AssertionError(phase)


def table(net: PetriNet, side: str) -> dict[str, float]:
    return net.settle(initial_marking(net, active=side, step="main1", life=20) | {
        f"bf:{side}:{NAME}": 1.0, f"bf:{side}:Bear": 1.0, f"creatures:{side}": 2.0, f"perms:{side}": 2.0,
        f"once:{side}:{NAME}": 1.0})


@SIDES
@pytest.mark.parametrize("attacker", [NAME, "Bear", None])
def test_only_after_it_attacked(net: PetriNet, side: str, attacker: str | None) -> None:
    marking = table(net, side)
    assert not boasts(net, marking, side)
    marking = until(net, marking, f"{side}:declareAttackers")
    if attacker:
        marking = net.settle(net.fire(marking, net.transitions[f"attack:{side}:{attacker}"]))
    assert boasts(net, marking, side) == (attacker == NAME)
    second = until(net, marking, f"{side}:main2")
    assert boasts(net, second, side) == (attacker == NAME)
    foe = "opponent" if side == "me" else "me"
    assert not boasts(net, until(net, second, f"{foe}:upkeep"), side)  # another turn


@pytest.mark.parametrize(("kind", "turn", "open_"), [("attackerDeclared", 3, True), ("attackerDeclared", 2, False), ("blockerDeclared", 3, False)])
def test_the_attacks_the_engine_lists(net: PetriNet, kind: str, turn: int, open_: bool) -> None:
    def card(instance: str, definition: dict[str, Any]) -> dict[str, Any]:
        return {"instanceId": instance, "owner": "p1", "controller": "p1", "definition": definition, "tapped": True}

    def player(name: str, *battlefield: dict[str, Any]) -> dict[str, Any]:
        return {"id": name, "life": 20, "hand": [], "graveyard": [], "exile": [], "battlefield": list(battlefield)}

    observation = {"players": [player("p1", card("b", CARD), card("o", BEAR)), player("p2")], "activePlayerId": "p1",
                   "step": "main2", "turnNumber": 3, "events": [
                       {"kind": kind, "turnNumber": turn, "playerId": "p1", "cardInstanceId": "b", "detail": {}}]}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert bool(marking.get(f"attackedThisTurn:me:{NAME}")) == open_


@SIDES
@pytest.mark.parametrize(("cards", "open_"), [(6, False), (7, True)])
def test_an_activation_with_a_target_waits_for_its_condition(side: str, cards: int, open_: bool) -> None:
    # threshold: "activate only if there are seven or more cards in your graveyard", for the move held on the stack too
    net = build_petri_net([PIT, BEAR] * 4, [PIT, BEAR] * 4)
    marking = net.settle(initial_marking(net, active=side, step="main1", life=20) | {
        f"bf:{side}:Cabal Pit": 1.0, f"lands:{side}": 1.0, f"bf:{side}:Bear": 1.0, f"creatures:{side}": 1.0, f"perms:{side}": 2.0,
        f"mana:{side}:B": 1.0, f"mana:{side}": 1.0, f"gy:{side}": float(cards), f"gy:{side}:Bear": 3.0, f"gy:{side}:Cabal Pit": 1.0})
    aimed = [t for t in net.enabled_transitions(marking) if t.kind == "activate" and t.side == side and t.provenance.get("target")]
    assert bool(aimed) == open_
