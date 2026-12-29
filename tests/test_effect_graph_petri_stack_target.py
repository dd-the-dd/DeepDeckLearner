"""A spell that must target a spell or an ability is no choice while none is on the stack (CR 601.2c; rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "stack_target_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS["Island"] = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
DECK = [CARDS[n] for n in CARDS for _ in range(4)]
COUNTERS = ("Force of Will", "Daze", "Flusterstorm", "Stifle")


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net(DECK, DECK)


def hand(net: PetriNet, side: str, *names: str, **more: float) -> dict[str, float]:
    held = {f"hand:{side}:{n}": float(names.count(n)) for n in names}
    return net.settle(initial_marking(net, active=side, step="main1", life=20) | held | {
        f"hand:{side}": float(len(names)), f"mana:{side}": 6, f"mana:{side}:U": 6, f"bf:{side}:Island": 1, f"lands:{side}": 1,
        f"perms:{side}": 1} | more)


def offered(net: PetriNet, side: str, marking: dict[str, float]) -> set[str]:
    mover = Mover(net, side, relevant=None, own_turn_moves=True, likely_only=True)
    return {t.id for steps, _ in mover.moves(marking) if (t := net.transitions[steps[-1].transition]).kind == "cast"}


@pytest.mark.parametrize("side", ["me", "opponent"])
@pytest.mark.parametrize("name", COUNTERS)
def test_no_way_to_cast_it_with_an_empty_stack(net: PetriNet, name: str, side: str) -> None:
    marking = hand(net, side, name, "Brainstorm")
    casts = offered(net, side, marking)
    assert f"cast:{side}:Brainstorm" in casts and not any(name == net.transitions[t].card for t in casts)
    assert net.unclassified["target:ownSpell"]  # (the caster's own spell, a legal target, is reported)


@pytest.mark.parametrize("side", ["me", "opponent"])
def test_an_ability_the_net_has_waiting_is_a_target(net: PetriNet, side: str) -> None:
    other = "opponent" if side == "me" else "me"
    marking = hand(net, side, "Stifle") | {f"trig:{other}:Orcish Bowmasters:1": 1.0}
    casts = {t.id for t in net.enabled_transitions(marking) if t.card == "Stifle" and t.kind == "cast" and t.id not in net.needs_stack}
    assert casts == {f"cast:{side}:Stifle@trig:{other}:Orcish Bowmasters:1"}


def test_a_spell_with_another_mode_or_no_such_target_stays_a_choice(net: PetriNet) -> None:
    casts = {net.transitions[t].card for t in offered(net, "me", hand(net, "me", "Brainstorm", "Prismari Charm", **{"mana:me:R": 1}))}
    assert casts == {"Brainstorm", "Prismari Charm"}


def test_a_reader_of_the_stack_may_still_pay_for_one(net: PetriNet) -> None:
    marking = hand(net, "me", "Flusterstorm")
    move = net.transitions["cast:me:Flusterstorm"]
    assert Mover(net, "me", relevant=None, own_turn_moves=True).with_mana(marking, move) == []
