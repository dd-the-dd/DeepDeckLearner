"""The relaxation's counts on a net whose tokens multiply past 64 bits: none wraps, the plan says it is not exact, and
the compiled kernel, when built, says the same as the Python (`relaxed.FIRES_CAP`)."""

from __future__ import annotations

import pytest

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.components import kernel_relaxed, py_relaxed
from deepdeck_examples.effect_graph.petri import (
    PetriNet,
    Transition,
    add_control_net,
    const,
    initial_marking,
    rules_net,
)
from deepdeck_examples.effect_graph.relaxed import CAPPED_FIRES, FIRES_CAP, HResult

built = pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")
TIMES = 1000


def growing(steps: int, asked: float) -> tuple[PetriNet, dict[str, float]]:
    """Each token of a step gives a thousand of the next; the last step's `asked` tokens win."""
    net = rules_net(("me", "you"))
    for i in range(steps + 1):
        net.place(f"step{i}", "rule", "me")
    for i in range(steps):
        net.add(Transition(f"grow{i}", "activate", "me", inputs=[(f"step{i}", const(1))], outputs=[(f"step{i + 1}", const(TIMES))]))
    net.add(Transition("win", "activate", "me", inputs=[(f"step{steps}", const(asked))], outputs=[("lifeLost:you", const(20))]))
    add_control_net(net)
    return net, initial_marking(net, active="me", step="main1", life=20) | {"step0": 1.0}


def said(result: HResult) -> tuple[object, ...]:
    return result.h, result.hmax, result.passes, result.plan, result.layers, result.jumps, result.capped, result.capped_by


def test_counts_that_fit_are_exact() -> None:
    net, marking = growing(4, 1e9)
    result = py_relaxed(net, "me").evaluate(marking)
    assert (result.plan["grow3"], result.plan["grow2"], result.plan["grow0"]) == (10 ** 6, 10 ** 3, 1)
    assert not result.capped and result.h == sum(result.plan.values())


def test_counts_past_64_bits_stay_at_the_cap_and_say_so() -> None:
    net, marking = growing(9, 1e26)
    result = py_relaxed(net, "me").evaluate(marking)
    assert result.plan["grow8"] == FIRES_CAP and result.h == FIRES_CAP  # 1e23 firings asked
    assert all(0 < n <= FIRES_CAP for n in result.plan.values())
    assert result.capped and result.capped_by == CAPPED_FIRES
    assert result.actions >= 0 and result.passes >= 0


@built
@pytest.mark.parametrize(("steps", "asked"), [(4, 1e9), (5, 1e15), (6, 9e15), (6, 1e17), (7, 1e19), (9, 1e26)])
def test_the_kernel_counts_as_the_python(steps: int, asked: float) -> None:
    net, marking = growing(steps, asked)
    assert said(kernel_relaxed(net, "me").evaluate(marking)) == said(py_relaxed(net, "me").evaluate(marking))
