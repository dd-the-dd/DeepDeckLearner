"""Disproven with proof or without: a disproof that rests on a cut (a cycle cut, a relaxation whose
inf proves nothing, my moves filtered down to none, the turn's end with a win left) is `UNPROVEN`,
never a certain loss (`effect_graph/adversarial.py`, `DISPROOF_SOURCES`)."""

from __future__ import annotations

import asyncio
import math
from typing import Any

import pytest
from test_net_adversary import ME, WURM, Stub, card, decision, position

from deepdeck_examples.effect_graph import relaxed
from deepdeck_examples.effect_graph.adversarial import (
    DISPROVEN,
    EXTRAPOLATION,
    FILTERED,
    HORIZON,
    INF,
    REAL,
    SHARED_DISPROVEN,
    UNPROVEN,
    UNSERVED,
    AdversarialResult,
    AndOrSearch,
    Node,
)
from deepdeck_examples.effect_graph.parallel import ParallelProver
from deepdeck_examples.effect_graph.petri import (
    ORDER,
    Guard,
    PetriNet,
    Transition,
    const,
    phase_place,
)
from deepdeck_examples.effect_graph.relaxed import Relaxation
from deepdeck_examples.effect_graph.shared_table import SharedTable
from deepdeck_examples.net_adversary import AdversarialPlannerAgent


def _search() -> AndOrSearch:
    search = AndOrSearch(position(["Wurm"])[0], "me")
    search.propagated = 0
    search.expanded = 0
    return search


def _link(parent: Node, *children: Node) -> None:
    parent.evaluated = True
    parent.children = [((), child) for child in children]
    for child in children:
        child.evaluated = True
        child.parents.append(parent)


def _loss(n: float) -> Node:
    """A finished game I lost: a disproof with proof."""
    return Node({"x": n}, mine=True, pn=INF, dn=0.0, evaluated=True, terminal="loss")


def _run(search: AndOrSearch, root: Node) -> None:
    memory: dict[str, Any] = {"budget": 1e12, "cleared": False, "next": 10**9}
    search._run(root, frozenset(), True, 0, 100, math.inf, memory)


def test_a_line_that_only_comes_back_to_an_earlier_position_is_unproven() -> None:
    search = _search()
    # my only move forward leads back to where I was (the opponent passes back); the other loses
    root, back = Node({"x": 0.0}, mine=True), Node({"x": 1.0}, mine=False)
    _link(root, back, _loss(2.0))
    _link(back, root)
    AndOrSearch._update(back)
    AndOrSearch._update(root)
    assert not root.disproven
    _run(search, root)
    assert root.disproven and root.cut and back.cut and back.loops == frozenset({id(root)})
    assert search.verdict(root) == UNPROVEN and search.cuts == 1


def test_a_reply_that_wins_for_the_opponent_against_everything_is_a_disproof_with_proof() -> None:
    search = _search()
    root, answer = Node({"x": 0.0}, mine=True), Node({"x": 1.0}, mine=False)
    win = Node({"x": 3.0}, mine=True, pn=0.0, dn=INF, evaluated=True, terminal="win")
    _link(root, answer)
    _link(answer, win, _loss(2.0))  # the opponent has a reply I lose to
    AndOrSearch._update(answer)
    AndOrSearch._update(root)
    _run(search, root)
    assert root.disproven and not root.cut and search.verdict(root) == DISPROVEN


def test_or_is_unproven_when_one_branch_is_cut_and_another_truly_refuted() -> None:
    search = _search()
    root = Node({"x": 0.0}, mine=True)
    looping, refuted = Node({"x": 1.0}, mine=False), Node({"x": 2.0}, mine=False)
    _link(root, looping, refuted)
    _link(looping, root)
    _link(refuted, _loss(3.0))
    for node in (looping, refuted, root):
        AndOrSearch._update(node)
    assert refuted.disproven and not refuted.cut
    _run(search, root)
    assert root.disproven and search.verdict(root) == UNPROVEN


def test_and_takes_the_flag_of_its_disproven_children() -> None:
    cut = Node({"x": 1.0}, mine=True, pn=INF, dn=0.0, evaluated=True, cut=True)
    # one answer of the opponent's is refuted through a cut only, another truly: a proof
    both = Node({"x": 0.0}, mine=False)
    _link(both, cut, _loss(2.0))
    AndOrSearch._update(both)
    assert both.disproven and not both.cut
    # its only disproven answer is a cut: no proof
    only = Node({"x": 4.0}, mine=False)
    _link(only, cut, Node({"x": 5.0}, mine=True, pn=3.0, dn=2.0))
    AndOrSearch._update(only)
    assert only.disproven and only.cut
    # an OR node over a sure and a cut disproof: no proof
    mine = Node({"x": 6.0}, mine=True)
    _link(mine, both, only)
    AndOrSearch._update(mine)
    assert mine.disproven and mine.cut


def test_a_cut_position_reached_another_way_is_still_no_proof() -> None:
    search = _search()
    root, back = Node({"x": 0.0}, mine=True), Node({"x": 1.0}, mine=False)
    _link(root, back, _loss(2.0))
    _link(back, root)
    AndOrSearch._update(back)
    AndOrSearch._update(root)
    _run(search, root)
    # the same position (one node in the transposition table) under another parent of mine
    other = Node({"x": 9.0}, mine=True)
    _link(other, back)
    AndOrSearch._update(other)
    assert other.disproven and other.cut and search.verdict(other) == UNPROVEN
    # a proof through the looping move stands: it is one
    root.pn, root.dn = 0.0, INF
    AndOrSearch._update(back)
    assert back.proven and not back.cut


def test_a_cut_disproof_is_never_published_nor_read_back_as_a_proven_one() -> None:
    search = _search()
    table = SharedTable(slots=1 << 10)
    try:
        search.shared = table
        root, back = Node({"x": 0.0}, mine=True), Node({"x": 1.0}, mine=False)
        _link(root, back, _loss(2.0))
        _link(back, root)
        AndOrSearch._update(back)
        AndOrSearch._update(root)
        _run(search, root)
        assert root.disproven and root.cut
        assert table.lookup(search.shared_key(root)) is None
        assert table.lookup(search.shared_key(back)) is None
        # a disproof with proof is published, and another search reads it back as one
        sure = Node({"x": 7.0}, mine=False)
        _link(sure, _loss(8.0))
        AndOrSearch._update(sure)
        search._publish(sure)
        assert table.lookup(search.shared_key(sure)) == (SHARED_DISPROVEN, 0, 0)
        reader = _search()
        reader.shared = table
        copy = Node({"x": 7.0}, mine=False)
        assert reader._import(copy) and copy.disproven and not copy.cut
    finally:
        table.close()


def test_a_relaxation_out_of_layers_is_an_unproven_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = position(["Wurm", "Ox"])
    whole = Relaxation(net, "me", budgets=True).evaluate(net.settle(marking))
    assert whole.h < INF and not whole.capped
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    monkeypatch.setattr(relaxed, "MAX_LAYERS", 1)  # the win needs more layers than that
    capped = Relaxation(net, "me", budgets=True).evaluate(net.settle(marking))
    assert capped.h == INF and capped.capped
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == UNPROVEN and result.root is not None and result.root.cut


def test_parallel_workers_report_an_unproven_disproof() -> None:
    split = ParallelProver.__new__(ParallelProver)
    split.mode = "split"
    assert split.verdict([DISPROVEN, DISPROVEN], False) == DISPROVEN
    assert split.verdict([DISPROVEN, UNPROVEN], False) == UNPROVEN
    assert split.verdict([UNPROVEN, "budget"], False) == "budget"
    portfolio = ParallelProver.__new__(ParallelProver)
    portfolio.mode = "portfolio"
    assert portfolio.verdict(["budget", UNPROVEN], False) == UNPROVEN
    assert portfolio.verdict([UNPROVEN, DISPROVEN], False) == DISPROVEN
    assert portfolio.verdict([UNPROVEN], True) == "proven"


class _Prover:
    """A proof search whose root comes out with `status` (in place of the worker processes)."""

    def __init__(self, status: str) -> None:
        self.status = status
        self.last: list[dict[str, Any]] = []  # the workers' replies (`_record_workers`): none here

    def prove(self, search: AndOrSearch, marking: Any, *, max_nodes: int, max_seconds: float) -> AdversarialResult:
        root = Node(dict(marking), mine=True, pn=INF, dn=0.0, evaluated=True, cut=self.status == UNPROVEN)
        return AdversarialResult("pns", self.status, root=root, nodes=5)

    def load(self, net: Any, side: str) -> None:
        pass  # (the workers' net load, `ParallelProver.load`)

    def close(self) -> None:
        pass


@pytest.mark.parametrize(("status", "fallback"), [(UNPROVEN, "budget"), (DISPROVEN, "dead")])
def test_the_follower_plays_on_after_an_unproven_disproof(status: str, fallback: str) -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=2000, pns_ms=2000, expectimax_ms=2000)
    agent.workers = 2
    agent._prover = _Prover(status)
    agent.use_deck([{**WURM, "quantity": 1}])
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    asyncio.run(agent.make_decision(decision("priority", "precombatMain", options, [card("w1", WURM, ME)])))
    assert agent.counters[f"pns.{status}"] == 1
    assert agent.counters["root.unprovenDisproof"] == (1 if status == UNPROVEN else 0)
    # best play: Playbook v2 under the expectimax's veto, as for a budget
    assert agent.counters[f"fallback.{fallback}"] >= 1 and stub.calls >= 1
    plan = (agent.last_decision_explanation or {})["netPlan"]
    assert plan["fallback"] == fallback and plan["expectimax"]["mode"] == "expectimax"  # type: ignore[index]


# -- every disproof that is no proof is flagged (`DISPROOF_SOURCES`) ---------------------------------

EVERY = 52
"""Two rounds of the two-player turn (`Relaxation.period` = 26 layers): a producer spending this
much of a clock that grows by one a layer fires once every other round."""


def slow_producer(*, tick: bool = True, reachable: bool = True) -> tuple[PetriNet, dict[str, float]]:
    """A clock that grows by one each time `tick` fires (free: it only reads a source), a producer
    spending `EVERY` of it per coin, and the win once five coins are there (`reachable`: or a
    token nothing makes is needed too). In the relaxed graph the producer fires once every
    `EVERY` layers: the round after its first coin grows the clock and no coin."""
    net = PetriNet(["me", "you"])
    if tick:
        net.add(Transition("tick", "activate", "me", reads=[("source:me", const(1))],
                           outputs=[("clock:me", const(1))]))
    net.add(Transition("slow", "activate", "me", inputs=[("clock:me", const(EVERY))],
                       outputs=[("coin:me", const(1))]))
    needs = [("coin:me", const(5))] + ([] if reachable else [("gem:me", const(1))])
    net.add(Transition("finish", "activate", "me", reads=needs, outputs=[("Victory:me", const(1))]))
    return net, {"source:me": 1.0, phase_place("me", "main1"): 1.0}


def test_a_producer_firing_every_other_round_is_capped_not_a_sound_inf() -> None:
    net, marking = slow_producer()
    relaxation = Relaxation(net, "me")
    assert relaxation.period * 2 == EVERY
    result = relaxation.evaluate(marking)
    # the last round grew the clock and no coin: the extrapolation finds nothing to unblock, but
    # the producer still fires (the goal is five coins away, a few hundred layers)
    assert result.h == INF and result.capped and result.capped_by == relaxed.CAPPED_EXTRAPOLATION
    assert result.to_dict()["cappedBy"] == "extrapolation"


def test_an_unreachable_goal_stays_a_sound_inf() -> None:
    # nothing fires at all
    net, marking = slow_producer(tick=False)
    result = Relaxation(net, "me").evaluate(marking)
    assert result.h == INF and not result.capped and result.capped_by == ""
    # the clock grows for ever, but the win needs a token nothing makes: the round's
    # extrapolation is a proof (nothing that can still fire leads to the goal)
    net, marking = slow_producer(reachable=False)
    result = Relaxation(net, "me").evaluate(marking)
    assert result.h == INF and not result.capped and result.jumps == 0


def test_a_pump_whose_goal_is_past_the_search_is_unproven() -> None:
    net, marking = slow_producer()
    search = AndOrSearch(net, "me")
    result = search.prove(marking, max_nodes=50, max_seconds=10)
    # a real win (260 ticks, five coins), past the relaxation's extrapolation and the budget
    assert result.status == UNPROVEN and result.root is not None and result.root.cut
    assert result.disproofs == {EXTRAPOLATION: 1}


def test_a_position_with_no_win_at_all_stays_disproven() -> None:
    for net, marking in (slow_producer(tick=False), slow_producer(reachable=False)):
        result = AndOrSearch(net, "me").prove(marking, max_nodes=50, max_seconds=10)
        assert result.status == DISPROVEN and result.root is not None and not result.root.cut
        assert result.disproofs == {REAL: 1}


def _waiting_draw(library: float) -> tuple[PetriNet, dict[str, float]]:
    """I win at the end of my step, which waits for a draw of theirs. The draw needs a card of
    their library."""
    net = PetriNet(["me", "you"])
    net.add(Transition("end", "pass", "me", inputs=[(phase_place("me", "main1"), const(1))],
                       guards=[Guard("drawReq:you", "<=", const(0), ORDER)], outputs=[("Victory:me", const(1))]))
    net.add(Transition("draw", "draw", "you", inputs=[("drawReq:you", const(1)), ("lib:you", const(1))],
                       outputs=[("hand:you", const(1))]))
    return net, {"drawReq:you": 1.0, "lib:you": library, phase_place("me", "main1"): 1.0}


def test_a_request_nobody_can_serve_is_no_proof_of_the_loss() -> None:
    net, marking = _waiting_draw(library=1)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=50, max_seconds=10).status == "proven"
    # no card the net can draw: the step never ends, a gap of the net and not a loss
    net, marking = _waiting_draw(library=0)
    search = AndOrSearch(net, "me")
    assert search.unserved(marking) and not search.unserved({**marking, "drawReq:you": 0.0})
    result = search.prove(marking, max_nodes=50, max_seconds=10)
    assert result.status == UNPROVEN and result.disproofs == {UNSERVED: 1}


def _one_move(**provenance: Any) -> tuple[PetriNet, dict[str, float]]:
    """My one move, and it wins."""
    net = PetriNet(["me", "you"])
    net.add(Transition("win", "activate", "me", inputs=[("key:me", const(1))],
                       outputs=[("Victory:me", const(1))], provenance=dict(provenance)))
    return net, {"key:me": 1.0, phase_place("me", "main1"): 1.0}


def test_my_moves_filtered_down_to_none_are_no_proof_of_the_loss() -> None:
    # the search leaves the move out (`likely_only`) while it is legal: no proof
    net, marking = _one_move(unlikely=True)
    result = AndOrSearch(net, "me").prove(marking, max_nodes=50, max_seconds=10)
    assert result.status == UNPROVEN and result.disproofs == {FILTERED: 1}
    # the Engine refused it (`banned`): no legal move at all, a real loss
    net, marking = _one_move()
    search = AndOrSearch(net, "me")
    search.ban(["win"])
    result = search.prove(marking, max_nodes=50, max_seconds=10)
    assert result.status == DISPROVEN and result.disproofs == {REAL: 1}
    assert AndOrSearch(net, "me").prove(marking, max_nodes=50, max_seconds=10).status == "proven"


def test_the_turn_end_is_a_cut_unless_no_win_is_left() -> None:
    net, marking = _one_move()
    search = AndOrSearch(net, "me")
    later = Node({"key:me": 1.0}, mine=False)  # not my turn any more, and a win is still there
    search._init(later, True)
    assert later.terminal == HORIZON and later.disproven and later.cut
    over = Node({}, mine=False)  # not my turn, and nothing wins any more
    search._init(over, True)
    assert over.terminal == HORIZON and over.disproven and not over.cut
    assert search.disproofs == {HORIZON: 1, REAL: 1}
