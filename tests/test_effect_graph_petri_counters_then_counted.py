"""An ability that puts a counter on its permanent, then counts them: the new one counts. Rules as compiled, both players."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "counters_then_counted_ir.json").read_text(encoding="utf-8"))["cards"]
SPARK = {"name": "Spark", "typeLine": "Instant", "manaCost": "{R}", "rules": []}
SIDES = pytest.mark.parametrize("side", ["me", "opponent"])


@pytest.fixture(scope="module")
def net() -> PetriNet:
    deck = [c for c in (*CARDS.values(), SPARK) for _ in range(4)]
    return build_petri_net(deck, deck)


def position(net: PetriNet, side: str, card: str, counter: str, held: int, **more: float) -> dict[str, float]:
    marking = initial_marking(net, active=side, step="main1", life=20) | {
        f"bf:{side}:{card}": 1.0, f"perms:{side}": 1.0, f"pctr:{side}:{card}:{counter}": float(held),
        f"mana:{side}": 6.0, f"mana:{side}:R": 3.0, f"mana:{side}:U": 3.0}
    return net.settle(marking | {k.replace("SIDE", side).replace("__", ":"): v for k, v in more.items()})


@SIDES
@pytest.mark.parametrize(("card", "counter"), [("The One Ring", "burden"), ("Insight Engine", "charge")])
@pytest.mark.parametrize("held", [0, 3])
def test_the_counter_just_put_is_counted(net: PetriNet, side: str, card: str, counter: str, held: int) -> None:
    marking = position(net, side, card, counter, held)
    move = next(t for t in net.enabled_transitions(marking) if t.kind == "activate" and t.side == side and t.card == card)
    after = net.fire(marking, move)
    assert after[f"pctr:{side}:{card}:{counter}"] == held + 1 and after[f"drawReq:{side}"] == held + 1


@SIDES
@pytest.mark.parametrize("held", [0, 2])
def test_the_damage_of_a_trigger_that_puts_one_first(net: PetriNet, side: str, held: int) -> None:
    marking = position(net, side, "Aria of Flame", "verse", held, hand__SIDE=1.0, hand__SIDE__Spark=1.0)
    foe = "opponent" if side == "me" else "me"
    cast = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.side == side and t.card == "Spark")
    after = net.settle(net.fire(marking, cast))
    hits = [net.settle(net.fire(after, t)).get(f"lifeLost:{foe}", 0) for t in net.enabled_transitions(after) if t.card == "Aria of Flame"] \
        or [after.get(f"lifeLost:{foe}", 0)]
    assert max(hits) == held + 1


@SIDES
def test_a_loss_that_puts_none_counts_those_there(net: PetriNet, side: str) -> None:
    """The Ring's upkeep: one life for each counter, and no new counter."""
    ring = next(t for t in net.transitions.values() if t.card == "The One Ring" and t.side == side and t.kind == "trigger" and
                any(p == f"lifeLost:{side}" for p, _ in t.outputs))
    lost = dict(ring.outputs)[f"lifeLost:{side}"]
    assert lost.value({f"pctr:{side}:The One Ring:burden": 3.0}) == 3
