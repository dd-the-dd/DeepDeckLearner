"""The proof search on several processes (`effect_graph/parallel.py`)."""

from __future__ import annotations

import time
from typing import Any

from test_net_adversary import position

from deepdeck_examples.effect_graph import parallel
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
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
