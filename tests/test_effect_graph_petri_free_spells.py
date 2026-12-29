""""If no mana was spent to cast it, counter that spell" (Lavinia, Boromir, Vexing Bauble; Void Mirror for coloured mana), with
the rules as compiled."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet, Transition

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "free_spells_ir.json").read_text(encoding="utf-8"))["cards"]
SPELLS = ["Lotus Petal", "Ornithopter", "Dark Ritual", "Sol Ring", "Frogmite", "Gitaxian Probe"]
LAVINIA, BOROMIR, BAUBLE, MIRROR = LOCKS = [
    "Lavinia, Azorius Renegade", "Boromir, Warden of the Tower", "Vexing Bauble", "Void Mirror"]
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def nets() -> dict[str, PetriNet]:
    return {lock: build_petri_net(deck := [CARDS[n] for n in (lock, *SPELLS) for _ in range(4)], deck) for lock in LOCKS}


def casts(net: PetriNet, side: str, name: str, lock: str = "", *, mine: bool = False, tapped: bool = False, artifacts: int = 0,
          **mana: int) -> tuple[dict[str, float], list[Transition]]:
    keeper = side if mine else "opponent" if side == "me" else "me"
    marking = initial_marking(net, active=side, step="main1", life=20) | {
        f"hand:{side}:{name}": 1.0, f"hand:{side}": 1.0, f"mana:{side}": float(sum(mana.values())),
        **{f"mana:{side}:{c}": float(n) for c, n in mana.items()}, f"lands:{side}": 9.0, f"artifacts:{side}": float(artifacts)}
    if lock:
        marking |= {f"{'tapped' if tapped else 'bf'}:{keeper}:{lock}": 1.0, f"perms:{keeper}": 1.0}
    marking = net.settle(marking)
    return marking, [t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.side == side and t.card == name]


@SIDES
@pytest.mark.parametrize("lock", LOCKS)
@pytest.mark.parametrize("name", ["Lotus Petal", "Ornithopter"])
def test_a_free_spell_is_lost_while_it_is_there(nets: dict[str, PetriNet], lock: str, name: str, side: str) -> None:
    assert casts(nets[lock], side, name)[1]
    assert not casts(nets[lock], side, name, lock, G=5)[1]
    assert not casts(nets[lock], side, name, lock, tapped=True)[1]


@SIDES
@pytest.mark.parametrize("lock", LOCKS)
def test_a_spell_paid_for_is_cast(nets: dict[str, PetriNet], lock: str, side: str) -> None:
    assert casts(nets[lock], side, "Dark Ritual", lock, B=1)[1]


@SIDES
@pytest.mark.parametrize(("lock", "own"), [(LAVINIA, True), (BOROMIR, True), (BAUBLE, False), (MIRROR, False)])
def test_whose_spells_it_names(nets: dict[str, PetriNet], lock: str, own: bool, side: str) -> None:
    assert bool(casts(nets[lock], side, "Lotus Petal", lock, mine=True)[1]) == own


@SIDES
def test_paid_with_life_is_no_mana(nets: dict[str, PetriNet], side: str) -> None:
    free, held = casts(nets[BAUBLE], side, "Gitaxian Probe", U=1)[1], casts(nets[BAUBLE], side, "Gitaxian Probe", BAUBLE, U=1)[1]
    assert len(free) > len(held) > 0
    assert not casts(nets[BAUBLE], side, "Gitaxian Probe", BAUBLE)[1]


@SIDES
@pytest.mark.parametrize(("artifacts", "may"), [(0, True), (2, True), (4, False)])
def test_a_cost_reduced_to_nothing(nets: dict[str, PetriNet], artifacts: int, may: bool, side: str) -> None:
    assert casts(nets[LAVINIA], side, "Frogmite", G=5, artifacts=artifacts)[1]
    assert bool(casts(nets[LAVINIA], side, "Frogmite", LAVINIA, G=5, artifacts=artifacts)[1]) == may


@SIDES
def test_a_generic_cost_needs_a_colour_under_the_mirror(nets: dict[str, PetriNet], side: str) -> None:
    assert casts(nets[MIRROR], side, "Sol Ring", C=1)[1] and not casts(nets[MIRROR], side, "Sol Ring", MIRROR, C=3)[1]
    marking, ways = casts(nets[MIRROR], side, "Sol Ring", MIRROR, C=1, R=1)
    assert ways and all(nets[MIRROR].fire(marking, t).get(f"mana:{side}:C") == 1 for t in ways)
    assert len(casts(nets[MIRROR], side, "Sol Ring", R=1, G=1)[1]) == 1  # one way, without it


def test_what_is_read_is_not_reported(nets: dict[str, PetriNet]) -> None:
    for net in nets.values():
        assert "edge:targets:stack" not in net.unclassified and not any(k.startswith("counter:manaSpent:castBy") for k in net.unclassified)


@SIDES
def test_the_other_cost_of_a_counterspell_spends_no_mana(side: str) -> None:
    deck = [CARDS[n] for n in (BAUBLE, "Force of Will", "Dark Ritual") for _ in range(4)]
    net = build_petri_net(deck, deck)
    ways = [t for t in net.transitions.values() if t.kind == "cast" and t.side == side and t.card == "Force of Will"]
    held = {any("Vexing Bauble" in g.place for g in t.guards) for t in ways}
    assert held == {True, False}  # its card and life, or its mana
    assert all((t.generic is None and not any(p == f"mana:{side}" for p, _ in t.inputs)) == any("Vexing Bauble" in g.place for g in t.guards)
               for t in ways)


@SIDES
def test_a_spell_that_cannot_be_countered_is_still_cast(side: str) -> None:
    free = {**CARDS["Supreme Verdict"], "manaCost": "{0}"}
    deck = [c for c in (CARDS[BAUBLE], free) for _ in range(4)]
    assert casts(build_petri_net(deck, deck), side, "Supreme Verdict", BAUBLE)[1]
