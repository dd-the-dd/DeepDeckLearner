"""The relaxed bound's firing budget is each move's own: a move the plan does not use, made possible
a layer early by mana already in the pool, never spends the card a later move of the plan needs.

The net: a card in hand is cast for {W}{B} and wins; a discard of that same card for {B} feeds a
second route that cannot finish. With {B} floating, the discard can fire in the first layer, while
the cast waits a layer for the land's {W}. A budget shared by the consumers of the card let the
discard spend it there, and the relaxed world lost a line that wins (h = inf)."""

from __future__ import annotations

import math

import pytest

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.petri import PetriNet, Transition, const
from deepdeck_examples.effect_graph.relaxed import Relaxation


def _net() -> PetriNet:
    net = PetriNet(("me", "you"))
    net.add(Transition("tap:W", "mana", "me", card="Land", inputs=[("bf:me:Land", const(1))],
                       outputs=[("tapped:me:Land", const(1)), ("mana:me:W", const(1)), ("mana:me", const(1))]))
    net.add(Transition("tap:B", "mana", "me", card="Swamp", inputs=[("bf:me:Swamp", const(1))],
                       outputs=[("tapped:me:Swamp", const(1)), ("mana:me:B", const(1)), ("mana:me", const(1))]))
    net.add(Transition("cast", "cast", "me", card="Spell",
                       inputs=[("hand:me:Spell", const(1)), ("mana:me:W", const(1)), ("mana:me:B", const(1)),
                               ("mana:me", const(2))],
                       outputs=[("Victory:me", const(1))]))
    net.add(Transition("discard", "activate", "me", card="Engine",
                       inputs=[("hand:me:Spell", const(1)), ("mana:me:B", const(1)), ("mana:me", const(1))],
                       outputs=[("charge:me", const(1))]))
    net.add(Transition("overload", "activate", "me", card="Engine", reads=[("charge:me", const(2))],
                       outputs=[("Victory:me", const(1))]))
    return net


START = {"bf:me:Land": 1.0, "hand:me:Spell": 1.0}
SWAMP_UNTAPPED = {**START, "bf:me:Swamp": 1.0}
B_FLOATING = {**START, "tapped:me:Swamp": 1.0, "mana:me:B": 1.0, "mana:me": 1.0}
"""The same position after tapping the swamp for exactly the {B} the winning cast needs."""


def test_floating_the_colour_a_later_cast_needs_keeps_h_finite() -> None:
    for budgets in (True, False):
        relaxed = Relaxation(_net(), "me", budgets=budgets)
        relaxed.kernel = None
        before = relaxed.evaluate(SWAMP_UNTAPPED)
        after = relaxed.evaluate(B_FLOATING)
        assert math.isfinite(before.h) and math.isfinite(after.h)
        assert after.plan == {"cast": 1, "tap:W": 1}  # the floating {B} is spent, not tapped again
        assert after.h <= before.h


def test_a_card_is_spent_once_by_the_plan() -> None:
    """The graph fires the discard and the cast of the one card; the plan, which shares the
    card between them, keeps only the cast."""
    relaxed = Relaxation(_net(), "me")
    relaxed.kernel = None
    result = relaxed.evaluate(SWAMP_UNTAPPED)
    assert result.plan == {"cast": 1, "tap:W": 1, "tap:B": 1} and result.h == 3


@pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")
def test_the_kernel_gives_the_same_h(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netkernel, "KEY", None)
    for budgets in (True, False):
        monkeypatch.setattr(netkernel, "ENABLED", False)
        python = Relaxation(_net(), "me", budgets=budgets)
        monkeypatch.setattr(netkernel, "ENABLED", True)
        compiled = Relaxation(_net(), "me", budgets=budgets)
        assert python.kernel is None and compiled.kernel is not None
        for marking in (START, SWAMP_UNTAPPED, B_FLOATING):
            a, b = python.evaluate(marking), compiled.evaluate(marking)
            assert (a.h, a.hmax, a.passes, a.plan, a.layers, a.jumps) == (b.h, b.hmax, b.passes, b.plan, b.layers,
                                                                         b.jumps)
