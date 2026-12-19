"""The proof search on several processes (`effect_graph/parallel.py`)."""

from __future__ import annotations

from test_net_adversary import position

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
