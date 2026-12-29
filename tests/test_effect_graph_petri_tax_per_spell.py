""""Each spell costs {1} more for each other spell that player has cast this turn" (Damping Sphere; rules as compiled)."""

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
    (Path(__file__).parent / "fixtures" / "tax_per_spell_ir.json").read_text(encoding="utf-8"))["cards"]
SPHERE = "Damping Sphere"
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


def other(side: str) -> str:
    return "opponent" if side == "me" else "me"


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [CARDS[n] for n in (SPHERE, "Dark Ritual", "Smash to Smithereens", "Shatterstorm", "Ornithopter") for _ in range(4)]
    return build_petri_net(deck, deck)


def start(net: PetriNet, side: str, spheres: int = 1, keeper: str | None = None, **hand: int) -> dict[str, float]:
    keeper = keeper or other(side)
    marking = initial_marking(net, active=side, step="main1", life=20) | {
        f"bf:{keeper}:{SPHERE}": float(spheres), f"perms:{keeper}": float(spheres), f"artifacts:{keeper}": float(spheres),
        f"mana:{side}": 30.0, f"mana:{side}:B": 10.0, f"mana:{side}:R": 10.0, f"mana:{side}:G": 10.0}
    for name, n in hand.items():
        marking[f"hand:{side}:{name.replace('_', ' ')}"] = float(n)
    return net.settle(marking | {f"hand:{side}": float(sum(hand.values()))})


def cast(net: PetriNet, marking: dict[str, float], side: str, name: str, target: str = "") -> tuple[dict[str, float], float]:
    """The position after the cast, and the mana it took."""
    t = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.side == side and t.card == name and target in t.id)
    taken = sum(w.value(marking) for p, w in t.inputs if p == f"mana:{side}") + (t.generic[1].value(marking) if t.generic else 0)
    after = net.settle(net.fire(marking, t))
    return (net.settle(net.resolve_held(after)) if net.waiting(after) else after), taken


@SIDES
@pytest.mark.parametrize("spheres", [1, 2])
def test_one_more_for_each_spell_already_cast(net: PetriNet, side: str, spheres: int) -> None:
    marking, paid = start(net, side, spheres, Dark_Ritual=4), []
    for _ in range(4):
        marking, taken = cast(net, marking, side, "Dark Ritual")
        paid.append(taken)
    assert paid == [1 + spheres * n for n in range(4)]


@SIDES
def test_the_spells_of_the_other_player_do_not_count(net: PetriNet, side: str) -> None:
    marking = start(net, side, Dark_Ritual=2) | {f"storm:{other(side)}": 3.0}
    assert cast(net, marking, side, "Dark Ritual")[1] == 1


@SIDES
def test_it_counts_the_spells_cast_before_it_came(net: PetriNet, side: str) -> None:
    marking, _ = cast(net, start(net, side, 0, Dark_Ritual=2, Damping_Sphere=2), side, "Dark Ritual")
    marking, taken = cast(net, marking, side, SPHERE)
    assert taken == 2
    marking, taken = cast(net, marking, side, SPHERE)
    assert taken == 4  # two spells cast, one Sphere
    assert cast(net, marking, side, "Dark Ritual")[1] == 1 + 2 * 3


@SIDES
@pytest.mark.parametrize("name", ["Smash to Smithereens", "Shatterstorm"])
def test_it_ends_as_the_last_one_leaves(net: PetriNet, side: str, name: str) -> None:
    marking = start(net, side, 1, Dark_Ritual=2, **{name.replace(" ", "_"): 1})
    marking, _ = cast(net, marking, side, "Dark Ritual")
    marking, _ = cast(net, marking, side, name, SPHERE if name != "Shatterstorm" else "")
    assert not marking.get(f"bf:{other(side)}:{SPHERE}") and cast(net, marking, side, "Dark Ritual")[1] == 1


@SIDES
def test_the_count_starts_again_with_the_turn(net: PetriNet, side: str) -> None:
    marking, _ = cast(net, start(net, side, Dark_Ritual=2), side, "Dark Ritual")
    held = [p for p in marking if p.startswith("perCast:")]
    assert held
    phases = {p: 0.0 for p in marking if p.startswith(("phase:", "window:"))}
    cleanup = {p: v for p, v in initial_marking(net, active=side, step="cleanup", life=20).items() if p.startswith(("phase:", "window:"))}
    after = net.settle(net.fire({**marking, **phases, **cleanup}, f"pass:{side}:cleanup"))
    assert not any(after.get(p) for p in held)


def test_a_position_shows_what_is_asked(net: PetriNet) -> None:
    player = {"life": 20, "hand": [], "library": [], "battlefield": [], "exile": [], "graveyard": []}
    sphere = {"instanceId": "b:1", "owner": "b", "controller": "b", "definition": {k: CARDS[SPHERE][k] for k in ("name", "typeLine")}}
    marking = marking_from_decision(net, {"playerId": "a", "observation": {
        "turnNumber": 4, "activePlayer": 0, "step": "precombatMain", "stack": [],
        "players": [{**player, "id": "a"}, {**player, "id": "b", "battlefield": [sphere]}],
        "events": [{"kind": "spellCast", "playerId": "a", "turnNumber": 4, "cardInstanceId": f"a:{n}"} for n in range(2)]}})
    assert [(p.rsplit(":", 1)[0], v) for p, v in marking.items() if p.startswith("perCast:")] == [(f"perCast:me:opponent:{SPHERE}", 2)]


@pytest.mark.parametrize(("name", "limit"), [("Roadside Blowout", "reduceOwnGenericCastingCost:targetWhere"),
                                             ("Alisaie Leveilleur", "reduceCastingCost:castOrdinal")])
def test_a_cost_changed_for_some_casts_only_is_reported(name: str, limit: str) -> None:
    net = build_petri_net([CARDS[name], CARDS["Ornithopter"]], [])
    assert net.unclassified[f"cost:{limit}"] == 1
