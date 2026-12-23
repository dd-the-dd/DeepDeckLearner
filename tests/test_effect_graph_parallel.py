"""The proof search on several processes (`effect_graph/parallel.py`)."""

from __future__ import annotations

import pickle
import threading
import time
from typing import Any

import pytest
from test_effect_graph_block_order import BEAR, PUP, THREE, _with_salve
from test_net_adversary import position

from deepdeck_examples.effect_graph import netkernel, parallel, search_state
from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Node
from deepdeck_examples.effect_graph.parallel import ParallelProver, proof_tree


def test_a_root_share_keeps_every_nth_first_move() -> None:
    net, marking = position(["Wurm", "Ox"])
    whole = AndOrSearch(net, "me")
    whole.prove(marking, max_nodes=1, max_seconds=10)
    moves = [steps for steps, _ in whole._root.children or []]  # type: ignore[union-attr]
    share = AndOrSearch(net, "me")
    share.root_part = (1, 2)
    share.prove(marking, max_nodes=1, max_seconds=10)
    assert [steps for steps, _ in share._root.children or []] == moves[1::2]  # type: ignore[union-attr]


def test_the_proof_tree_keeps_my_proven_move_and_every_answer() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    result = search.prove(marking, max_nodes=2000, max_seconds=10)
    tree = proof_tree(result.root)  # type: ignore[arg-type]
    assert tree.proven and not tree.parents
    stack = [tree]
    while stack:
        node = stack.pop()
        assert node.proven
        if node.children and node.terminal is None:
            assert not node.mine or len(node.children) == 1
            stack += [child for _, child in node.children]
    assert search.proof_line(tree) == (result.line, result.responses)


def test_two_workers_prove_what_one_search_proves_in_both_modes() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    alone = search.prove(marking, max_nodes=2000, max_seconds=10)
    for mode in ("split", "portfolio"):
        prover = ParallelProver(2, mode)
        try:
            result = prover.prove(search, marking, max_nodes=2000, max_seconds=30)
            assert result.status == "proven" and result.root is not None and result.root.proven
            assert [s.transition for steps, side in result.line if side == "me" for s in steps]
            assert len(prover.last) == 2 and len(prover.kernels) == 2
            assert alone.status == "proven" and result.responses  # each block answered, as alone
        finally:
            prover.close()


def test_a_search_started_leaves_the_parent_free_and_can_be_dropped() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    prover = ParallelProver(2, "portfolio")
    try:
        prover.start(search, marking, max_nodes=2000, max_seconds=30)
        until = time.perf_counter() + 30
        while not prover.settled() and time.perf_counter() < until:
            time.sleep(0.01)
        assert prover.settled()
        result = prover.finish()
        assert result.status == "proven" and result.verified is True and result.root is not None
        assert prover.over() and not prover.settled()  # nothing runs any more
        # a search nobody wants any more: the workers stop, and answer the next one
        pids = [p.pid for p in prover._processes]
        prover.start(search, {**marking, "startLife:opponent": 500.0}, max_nodes=10**9, max_seconds=600)
        prover.drop(within=30)
        assert all(r["status"] != "lost" for r in prover.last)
        again = prover.prove(search, marking, max_nodes=2000, max_seconds=30)
        assert again.status == "proven" and [p.pid for p in prover._processes] == pids
    finally:
        prover.close()


def test_a_slow_net_load_is_on_the_workers_clock_and_a_late_reply_keeps_the_pool(monkeypatch: Any) -> None:
    monkeypatch.setattr(parallel, "GRACE", 1.0)
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    prover = ParallelProver(2, "portfolio", share=False)
    try:
        prover._start()
        pids = [p.pid for p in prover._processes]
        # the workers take 3 s to load the net, the search waits 1.5 s: no one answers in time
        prover.load_delay = 3.0
        late = prover.prove(search, marking, max_nodes=2000, max_seconds=0.5)
        assert late.status == "budget" and all(r["status"] == "lost" for r in prover.last)
        # the pool is kept, with its net: the late replies are dropped, the next search answers
        assert [p.pid for p in prover._processes] == pids and prover._net is net
        result = prover.prove(search, marking, max_nodes=2000, max_seconds=20)
        assert result.status == "proven" and [p.pid for p in prover._processes] == pids
        assert all(r.get("job") == prover._job for r in prover.last)
        # a new net loads in 2 s of a 4 s search: each worker searches what is left and
        # answers before the deadline, with its wait and its nodes
        other, at = position(["Wurm", "Ox"])
        prover.load_delay = 2.0
        started = time.perf_counter()
        result = prover.prove(AndOrSearch(other, "me"), at, max_nodes=2000, max_seconds=4)
        assert time.perf_counter() - started < 4 + parallel.GRACE
        assert result.status == "proven" and [p.pid for p in prover._processes] == pids
        for reply in prover.last:
            assert reply["status"] != "lost" and "nodes" in reply
            assert reply["setupMs"] >= 1500 and reply["budgetMs"] <= 2500
    finally:
        prover.close()


def _salve(life: int) -> tuple[Any, dict[str, float]]:
    """Three 5/5s against two blockers, who may gain one life after blocks: I win at 4 life, not at 5."""
    return _with_salve(THREE, {"Bear": (BEAR, 1), "Pup": (PUP, 1)}, life, "phase:me:declareBlockers")


class _Pipe:
    """A worker's end of the pipe, in this process: the messages it is given, the answers it sends."""

    def __init__(self, *messages: Any) -> None:
        self.messages, self.sent = [*messages, None], []  # type: ignore[var-annotated]

    def recv(self) -> Any:
        return self.messages.pop(0)

    def send(self, message: Any) -> None:
        self.sent.append(message)

    def poll(self, timeout: float = 0.0) -> bool:
        return True


def _work(net: Any, marking: dict[str, float]) -> tuple[dict[str, Any], bool]:
    """One worker's answer to a search, and whether it stopped the others."""
    job = {"banned": [], "holdings": None, "card_value": 0.05, "marking": marking, "max_nodes": 4000, "max_seconds": 30,
           "horizon": True, "part": None, "shuffle": None, "block_order": "best-first"}
    net.kernel = None
    pipe, stop = _Pipe(("net", pickle.dumps(net), "me"), ("prove", job)), threading.Event()
    parallel._worker(pipe, stop, netkernel.ENABLED)  # type: ignore[arg-type]
    return pipe.sent[-1][1], stop.is_set()


@pytest.fixture
def few_blocks(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """The search takes no block by itself: the verification meets them all."""
    monkeypatch.setattr(search_state, "MAX_BLOCK_SETS", 1)
    monkeypatch.setattr(AndOrSearch, "_natural_block_sets", lambda *_: [])
    return monkeypatch


def test_the_worker_that_holds_the_tree_goes_on_checking_it(few_blocks: pytest.MonkeyPatch) -> None:
    few_blocks.setattr(search_state, "VERIFY_PASSES", 2)  # each round's check stops after two passes
    net, marking = _salve(4)
    reply, stopped = _work(net, marking)
    assert reply["status"] == "proven" and reply["verified"] is True and stopped
    assert reply["verify"]["passes"] > 2 and reply["verify"]["unsure"] == 18


def test_a_refused_proof_does_not_stop_the_other_workers(few_blocks: pytest.MonkeyPatch) -> None:
    few_blocks.setattr(search_state, "VERIFY_BLOCK_SETS", 2)
    few_blocks.setattr(search_state, "VERIFY_WALK_SHARE", 0.0)  # no time to walk: refused for good
    net, marking = _salve(4)
    reply, stopped = _work(net, marking)
    assert reply["status"] == "proven" and reply["verified"] is False and reply["tree"] is not None
    assert reply["verify"]["refused"] == "walkCap" and not stopped


@pytest.mark.parametrize(("life", "wins"), [(4, True), (5, False)])
def test_the_parent_goes_on_from_the_tree_of_a_refused_proof(few_blocks: pytest.MonkeyPatch, life: int, wins: bool) -> None:
    net, marking = _salve(life)
    worker = AndOrSearch(net, "me")
    worker.verify_passes = 0
    found = worker.prove(marking, max_nodes=4000, max_seconds=30)
    assert found.status == "proven" and found.verified is False and found.root is not None
    search = AndOrSearch(net, "me")
    prover = ParallelProver(2)
    prover._running = parallel._Running(search, net.settle(marking), time.perf_counter(), time.perf_counter() + 5)
    prover._running.replies = {
        0: {"status": "budget", "nodes": 5, "tree": None},
        1: {"status": "proven", "nodes": found.nodes, "tree": parallel._encoded(found.root), "imports": [],
            "verified": False, "verify": found.verify}}
    result = prover.finish()
    assert result.status == "proven" and result.verified is False and result.root is search._root
    again = search.prove(marking, max_nodes=4000, max_seconds=30, resume=True)
    fresh = AndOrSearch(net, "me").prove(marking, max_nodes=4000, max_seconds=30)
    assert search.resumed and again.status == fresh.status and again.verified is fresh.verified
    assert (again.status == "proven") is wins
    if wins:
        assert again.root is result.root and again.nodes < fresh.nodes  # what the worker found is not redone
    # my other moves were not in the copy: with the kept one beaten, they were made again
    assert wins or len(result.root.children or []) > 1


def test_a_proof_through_a_loop_step_is_not_taken() -> None:
    net, marking = position(["Wurm"])
    search = AndOrSearch(net, "me")
    leaf = Node(dict(marking), mine=False, pn=0.0)
    root = Node(net.settle(marking), mine=True, pn=0.0, children=[((parallel.Step("loop:a"),), leaf)])
    assert not search.take_tree(root) and search._tree is None and not leaf.parents
