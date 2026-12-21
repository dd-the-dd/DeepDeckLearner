"""A transition may take one place in two input arcs (a card cast from hand and a discard as its
cost, a sacrificed creature and a dying one): it needs what the arcs take together, so a firing
never leaves the place negative. Fixed amounts are taken first, then the weights that read the
marking take what is left. The compiled kernel (`netkernel`) does the same."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.petri import (
    Least,
    PetriNet,
    Transition,
    build_petri_net,
    const,
    initial_marking,
    tokens,
)

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def _net() -> PetriNet:
    net = PetriNet(("me", "opponent"))
    net.add(Transition("double", "cast", "me", inputs=[("hand:me", const(1)), ("hand:me", const(2))],
                       outputs=[("gy:me", const(3))]))
    # a death clamp read before the cost: the cost is still taken first
    net.add(Transition("clamp", "activate", "me", inputs=[("creatures:me", Least(const(1), tokens("creatures:me"))),
                                                          ("creatures:me", const(1))],
                       outputs=[("gy:me", const(1))]))
    return net


def test_two_inputs_on_one_place_need_their_sum() -> None:
    net = _net()
    double = net.transitions["double"]
    assert not net.enabled({"hand:me": 2}, double)
    assert net.enabled({"hand:me": 3}, double)
    assert net.fire({"hand:me": 3}, double) == {"gy:me": 3}


def test_a_clamp_takes_what_the_fixed_amount_leaves() -> None:
    net = _net()
    clamp = net.transitions["clamp"]
    assert not net.enabled({}, clamp)
    assert net.fire({"creatures:me": 1}, clamp) == {"gy:me": 1}
    assert net.fire({"creatures:me": 3}, clamp) == {"creatures:me": 1, "gy:me": 1}


@pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")
def test_the_kernel_takes_them_the_same_way() -> None:
    net = _net()
    kernel = netkernel.build_net_kernel(net)
    for place in ("hand:me", "creatures:me"):
        for n in range(5):
            marking = {place: float(n)}
            for t in net.transitions.values():
                assert kernel.enabled(marking, t) == net.enabled(marking, t)
                if net.enabled(marking, t):
                    assert kernel.fire(marking, t) == net.fire(marking, t)


def test_a_discard_as_an_additional_cost_needs_another_card() -> None:
    # "As an additional cost to cast this spell, discard a card": the spell alone cannot be cast
    net = build_petri_net([IR["Thrill of Possibility"]] * 10, [IR["Thrill of Possibility"]] * 10)
    cast = net.transitions["cast:me:Thrill of Possibility"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Thrill of Possibility": 1, "hand:me": 1, "mana:me": 2, "mana:me:R": 2})
    assert not net.enabled(marking, cast)
    marking["hand:me"] = 2
    assert net.enabled(marking, cast)
    assert net.fire(marking, cast).get("hand:me", 0.0) == 0.0


@pytest.mark.parametrize(("card", "transition", "place"), [
    ("Jace Beleren", "act:me:Jace Beleren:0", "once:me:Jace Beleren"),  # loyalty: once per turn
    # a loyalty cost is the walker's own loyalty (`loyalty:`), taken once (not also as `counters:`)
    ("Narset, Parter of Veils", "act:me:Narset, Parter of Veils:1:Narset, Parter of Veils",
     "loyalty:me:Narset, Parter of Veils"),
    ("Boseiju, Who Endures", "act:me:Boseiju, Who Endures:1@Boseiju, Who Endures", "hand:me"),  # channel
])
def test_a_cost_is_taken_once(card: str, transition: str, place: str) -> None:
    net = build_petri_net([IR[card]] * 10, [IR[card]] * 10)
    taken = [p for p, _ in net.transitions[transition].inputs]
    assert taken.count(place) == 1 and "counters:me" not in taken
