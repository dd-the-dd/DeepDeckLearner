"""The relaxed bound's firing budget on a place grown without bound (an untap loop many moves tap,
over many relaxed turns): no budget is spent on it, as in the net kernel, rather than failing."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.relaxed import Relaxation

FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}


def test_a_move_on_an_unbounded_place_fires_with_no_budget() -> None:
    net = build_petri_net([FOREST] * 20, [FOREST] * 20)
    relaxed = Relaxation(net, "me")
    tap = relaxed.compiled["mana:me:Forest:type:G"]
    hi = {"bf:me:Forest": float("inf")}
    assert relaxed._try(tap, hi, {}, 0, {})[0] == 1
    assert relaxed._try(tap, {"bf:me:Forest": 3.0}, {}, 0, {})[0] == 3
