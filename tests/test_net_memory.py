"""A long match keeps no more positions than `KEPT_POSITIONS` between two decisions."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri_net import PetriNet
from deepdeck_examples.effect_graph.win_share import WinShare
from deepdeck_examples.net_tree import TurnTreeAgent
from deepdeck_examples.net_value import KEPT_POSITIONS


def filled(each: int) -> WinShare:
    """An evaluator whose every table holds `each` positions, the opponent's seat and the replies included."""
    e = WinShare(AndOrSearch(PetriNet(["me", "opponent"]), "me"))
    tables: list[dict[Any, Any]] = [e._turns, e._steps, e._leaves]
    for player in ("me", "opponent"):
        seat = e.seat(player)
        seat._reply_mover()
        tables += [seat._h, *(mover._settled for mover in seat._movers())]
    for table in tables:
        table.update(dict.fromkeys(range(each)))
    assert e.cached() == each * len(tables)
    return e


@pytest.mark.parametrize(("each", "released"), [(10, False), (KEPT_POSITIONS // 20, True)])
def test_the_tables_of_every_net_are_emptied_together(each: int, released: bool) -> None:
    agent = TurnTreeAgent(SimpleNamespace())  # type: ignore[arg-type]
    kept = [filled(each) for _ in range(2)]
    agent._searches = {i: (e.net, SimpleNamespace(e=e)) for i, e in enumerate(kept)}  # type: ignore[misc]
    before = [e.cached() for e in kept]
    agent._release()
    assert [e.cached() for e in kept] == ([0, 0] if released else before)


def test_a_dropped_net_leaves_no_kernel_program(monkeypatch: pytest.MonkeyPatch) -> None:
    net = SimpleNamespace(kernel=object())
    monkeypatch.setattr(netkernel, "kernel_program", {id(net.kernel): None})
    netkernel.forget(net)
    netkernel.forget(SimpleNamespace())
    assert netkernel.kernel_program == {}
