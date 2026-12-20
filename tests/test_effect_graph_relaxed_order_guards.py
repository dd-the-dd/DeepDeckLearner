"""The relaxation ignores the guards that only put moves in order: a draw that waits, a move on
the stack. Never taking a token away, it would otherwise hold them closed for good."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import ORDER, build_petri_net, initial_marking
from deepdeck_examples.effect_graph.relaxed import Relaxation

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}


def test_passes_wait_for_a_draw_with_an_order_guard() -> None:
    net = build_petri_net([BEAR] * 10 + [FOREST] * 10, [BEAR] * 20)
    passes = [t for t in net.transitions.values() if t.kind == "pass"]
    waits = [g for t in passes for g in t.guards if g.place.startswith("drawReq:")]
    assert waits and all(g.family == ORDER for g in waits)


def test_a_waiting_draw_does_not_cut_the_relaxed_world() -> None:
    net = build_petri_net([BEAR] * 10 + [FOREST] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "lib:me": 5, "lib:me:Forest": 5})
    relaxed = Relaxation(net, "me")
    clear = relaxed.evaluate(net.settle(dict(marking))).h
    waiting = relaxed.evaluate({**net.settle(dict(marking)), "drawReq:me": 1.0}).h
    assert clear != float("inf") and waiting != float("inf")
