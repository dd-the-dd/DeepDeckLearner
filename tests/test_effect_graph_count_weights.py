"""A drain equal to a count: the relaxed graph makes it once per card, in the first layer it can, when
the permanents that raise the count may not be there yet. An inf found so is no proof of the loss."""

from __future__ import annotations

import random
from typing import Any

import pytest

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.adversarial import UNPROVEN, AndOrSearch
from deepdeck_examples.effect_graph.petri_net import (
    Guard,
    Lin,
    PetriNet,
    Transition,
    Unless,
    const,
    tokens,
)
from deepdeck_examples.effect_graph.proof_tree import CAPPED
from deepdeck_examples.effect_graph.relaxed import CAPPED_COUNT, INF, Relaxation

built = pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")
SYMBOLS = tokens("symbols:me")


def drain_net(charm: float = 2.0) -> PetriNet:
    """A drain equal to my symbols, a cheap charm that adds some, one card of each."""
    net = PetriNet(("me", "you"))
    net.add(Transition("charm", "cast", "me", card="Charm", outputs=[("symbols:me", const(charm))],
                       inputs=[("hand:me:Charm", const(1)), ("mana:me", const(1))]))
    net.add(Transition("drain", "cast", "me", card="Drain", outputs=[("lifeLost:you", SYMBOLS)],
                       inputs=[("hand:me:Drain", const(1)), ("mana:me", const(3))]))
    net.add(Transition("win", "claim", "me", reads=[("lifeLost:you", const(1))],
                       guards=[Guard("lifeLost:you", ">=", tokens("life:you"))], outputs=[("Victory:me", const(1))]))
    return net


def start(life: float) -> dict[str, float]:
    return {"phase:me:main1": 1.0, "hand:me:Charm": 1.0, "hand:me:Drain": 1.0, "mana:me": 4.0, "symbols:me": 2.0,
            "life:you": life}


def random_net(rng: random.Random) -> tuple[PetriNet, dict[str, float]]:
    """A few one-shot moves that raise counts, move tokens between counted places, drain by a count and
    feed each other: every way to play them can be listed (`wins`)."""
    net = PetriNet(("me", "you"))
    counted = ["a:me", "b:me", "c:me"]
    marking: dict[str, float] = {"life:you": float(rng.randint(2, 14)), "mana:me": float(rng.randint(2, 7))}
    for p in counted:
        marking[p] = float(rng.choice((0, 0, 1, 2)))

    def count() -> Any:
        terms = tuple((float(rng.choice((1, 1, 2))), p, False) for p in rng.sample(counted, rng.randint(1, 3)))
        weight = Lin(float(rng.choice((0, 0, 1))), terms)
        return Unless("shield:you", weight) if rng.random() < 0.15 else weight

    for i in range(rng.randint(2, 4)):
        card = f"hand:me:C{i}"
        marking[card] = float(rng.choice((1, 1, 2)))
        for v in range(rng.choice((1, 1, 2, 3))):  # the ways to make one card
            shape = rng.random()
            outputs: list[tuple[str, Any]]
            transfers: list[tuple[str, str]] = []
            if shape < 0.4:
                outputs = [(rng.choice(counted), const(rng.randint(1, 2)))]
            elif shape < 0.75:
                outputs = [("lifeLost:you", count())]
                if rng.random() < 0.4:
                    outputs.append((rng.choice(counted), const(1)))  # it counts itself, for the next ones
            elif shape < 0.88:
                outputs = [(rng.choice(counted), count())]  # a count that feeds a count
            else:
                outputs, transfers = [("lifeLost:you", const(1))], [tuple(rng.sample(counted, 2))]  # type: ignore[list-item]
            inputs: list[tuple[str, Any]] = [(card, const(1)), ("mana:me", const(rng.randint(0, 3)))]
            if rng.random() < 0.2:
                inputs.append((rng.choice(counted), const(1)))
            net.add(Transition(f"cast{i}{'~' * v}", "cast", "me", card=f"C{i}", inputs=inputs, outputs=outputs,
                               transfers=transfers, max_fires=1 if rng.random() < 0.1 else None))
    net.add(Transition("win", "claim", "me", reads=[("lifeLost:you", const(1))],
                       guards=[Guard("lifeLost:you", ">=", tokens("life:you"))], outputs=[("Victory:me", const(1))]))
    return net, {p: v for p, v in marking.items() if v}


def fewest(net: PetriNet, marking: dict[str, float]) -> float:
    """The fewest moves that win from `marking`, every order tried; inf when none does."""
    seen = {tuple(sorted(marking.items()))}
    level, n = [marking], 0
    while level:
        if any(m.get("Victory:me", 0.0) >= 1 for m in level):
            return n
        n += 1
        after = [net.fire(m, t) for m in level for t in net.enabled_transitions(m)]
        level = []
        for m in after:
            key = tuple(sorted(m.items()))
            if key not in seen:
                seen.add(key)
                level.append(m)
    return INF


def test_a_drain_whose_count_can_still_grow_is_no_proof_of_the_loss() -> None:
    net = drain_net()
    assert fewest(net, start(4.0)) == 3  # the charm, the drain, the win
    result = Relaxation(net, "me").evaluate(start(4.0))
    assert result.h == INF and result.capped and result.capped_by == CAPPED_COUNT
    searched = AndOrSearch(net, "me").prove(start(4.0), max_nodes=50, max_seconds=10)
    assert searched.status == UNPROVEN and searched.disproofs[CAPPED] == 1
    # out of reach whatever the order: the charm makes no difference, or there is none
    for lost, marking in ((drain_net(charm=0.0), start(4.0)), (net, {**start(4.0), "hand:me:Charm": 0.0})):
        result = Relaxation(lost, "me").evaluate(marking)
        assert result.h == INF and not result.capped


def test_a_drain_that_counts_itself_once_made_proves_the_loss() -> None:
    # it reads its count before it is there itself: made once, it never sees its own symbol
    net = drain_net()
    net.transitions["drain"].outputs.append(("symbols:me", const(1)))
    result = Relaxation(net, "me").evaluate({**start(3.0), "hand:me:Charm": 0.0})
    assert result.h == INF and not result.capped


def test_no_real_loss_where_some_order_wins() -> None:
    rng = random.Random(7)
    wins = grown = 0
    for _ in range(600):
        net, marking = random_net(rng)
        result = Relaxation(net, "me").evaluate(marking)
        won = fewest(net, marking) < INF
        wins += won
        grown += won and result.capped_by == CAPPED_COUNT
        assert not won or result.h < INF or result.capped
    assert wins > 100
    assert grown > 0  # these were called lost


@built
def test_the_kernel_reads_grown_counts_as_python_does(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_effect_graph_netkernel import _compare_relaxation

    monkeypatch.setattr(netkernel, "KEY", None)
    rng = random.Random(11)
    for _ in range(300):
        net, marking = random_net(rng)
        _compare_relaxation(net, [marking], monkeypatch)
    _compare_relaxation(drain_net(), [start(4.0), start(5.0)], monkeypatch)
