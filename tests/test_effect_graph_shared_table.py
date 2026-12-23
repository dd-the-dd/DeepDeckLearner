"""The table of solved positions shared by parallel proof workers (`effect_graph/shared_table.py`)."""

from __future__ import annotations

from typing import Any

from test_net_adversary import _against_slay, position

from deepdeck_examples.effect_graph.adversarial import (
    SHARED_DISPROVEN,
    SHARED_PROVEN,
    SOME_BLOCKS,
    AndOrSearch,
    Node,
    position_hash,
)
from deepdeck_examples.effect_graph.parallel import ParallelProver, _encode
from deepdeck_examples.effect_graph.shared_table import SLOT, SharedTable, key_hashes

KEY = position_hash((("bf:me:Wurm", 1.0), ("life:opponent", 5.0)), True, False, None, False)
WIDE = 1 << 62 | 1 << 40 | SOME_BLOCKS
"""Flags past 32 bits: the table keeps all 64."""


def approximate(mine: list[str]) -> tuple[Any, dict[str, float]]:
    """A position whose net has two approximation places (`approx…`)."""
    net, marking = position(mine)
    net.place("approxCounters", "rule", None, conserved=False)
    net.place("approxTargets", "rule", None, conserved=False)
    return net, marking


def test_a_published_result_is_read_back_with_its_flags_and_worker() -> None:
    table = SharedTable(slots=1 << 10, worker=3)
    try:
        assert table.lookup(KEY) is None
        table.publish(KEY, SHARED_PROVEN, WIDE)
        reader = SharedTable(table.name, 1 << 10, worker=0)  # another worker's view of the block
        assert reader.lookup(KEY) == (SHARED_PROVEN, WIDE, 3)
        reader.generation = 1  # the next search: the table reads as empty
        assert reader.lookup(KEY) is None
        reader.close()
    finally:
        table.close()


def test_a_torn_slot_reads_as_empty() -> None:
    table = SharedTable(slots=1 << 10)
    try:
        table.publish(KEY, SHARED_DISPROVEN, 0)
        home = (key_hashes(KEY)[0] & table.mask) * SLOT.size
        table.memory.buf[home + 24] ^= 0x10  # the payload changed, the checksum not
        assert table.lookup(KEY) is None
    finally:
        table.close()


def test_a_position_one_search_proves_is_solved_for_the_other() -> None:
    net, marking = position(["Wurm", "Ox"])
    table = SharedTable(slots=1 << 16)
    try:
        first = AndOrSearch(net, "me")
        first.shared = table
        alone = first.prove(marking, max_nodes=2000, max_seconds=10)
        assert alone.status == "proven" and table.published > 0
        second = AndOrSearch(net, "me")
        second.verify_proofs = False  # the imported root stays a leaf (the verification would open it)
        second.shared = SharedTable(table.name, 1 << 16, worker=1)
        again = second.prove(marking, max_nodes=2000, max_seconds=10)
        assert again.status == "proven" and again.nodes < alone.nodes
        assert second.shared.hits > 0
        assert again.root is not None and again.root.imported >= 0  # the root itself, from worker 0
        assert again.root.source == 0
        second.shared.close()
    finally:
        table.close()


def test_an_imported_proof_keeps_its_approximation_flags() -> None:
    net, marking = approximate(["Wurm", "Ox"])
    proof = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert proof.root is not None
    move = AndOrSearch.proven_move(proof.root)
    assert move is not None
    table = SharedTable(slots=1 << 16, worker=2)
    try:
        search = AndOrSearch(net, "me")
        search.verify_proofs = False  # the imported leaf stays one, with its flags
        assert {"approxCounters", "approxTargets"} <= set(search.approx_places)
        targets = 2 << search.approx_places.index("approxTargets")  # bit 1 + i for the i-th place
        # another worker proved my winning move's position, through an approximation
        table.publish(search.shared_key(move[1]), SHARED_PROVEN, targets | SOME_BLOCKS)
        search.shared = SharedTable(table.name, 1 << 16, worker=0)
        result = search.prove(marking, max_nodes=2000, max_seconds=10)
        assert result.status == "proven" and result.root is not None
        leaf = AndOrSearch.proven_move(result.root)
        assert leaf is not None and leaf[1].imported == targets | SOME_BLOCKS and leaf[1].source == 2
        assert search.approximations(result.root) == ["approxTargets"]
        assert not search.sound(result.root)
        # the root, proven over that leaf, is published with the flags it rests on
        assert search.shared.lookup(search.shared_key(result.root)) == (SHARED_PROVEN, targets | SOME_BLOCKS, 0)
        # and the flags survive the copy out of a worker
        rows, imports = _encode(result.root)
        assert [(w, rows[i][12]) for i, _, w in imports] == [(2, targets | SOME_BLOCKS)]
        from deepdeck_examples.effect_graph.parallel import _decoded

        assert search.approximations(_decoded(rows)) == ["approxTargets"]
        search.shared.close()
    finally:
        table.close()


def test_a_proof_node_flags_its_own_approximations() -> None:
    search = AndOrSearch(approximate(["Wurm"])[0], "me")
    leaf = Node({"approxCounters": 1.0}, mine=True, pn=0.0, terminal="win")
    answer = Node({}, mine=False, pn=0.0, some_blocks=True)
    answer.children = [((), leaf)]
    assert search._proof_flags(answer) == 2 | SOME_BLOCKS
    assert search.approximations(answer) == ["approxCounters"]


def test_a_disproof_after_a_cycle_cut_is_not_published() -> None:
    search = AndOrSearch(position(["Wurm"])[0], "me")
    table = SharedTable(slots=1 << 10)
    try:
        search.shared = table
        node = Node({"x": 1.0}, mine=True, pn=float("inf"), dn=0.0, cut=True)
        search._publish(node)
        assert table.lookup(search.shared_key(node)) is None and node.flags == -1  # looked at again later
        other = Node({"x": 2.0}, mine=True, pn=float("inf"), dn=0.0)  # a disproof with proof
        search._publish(other)
        assert table.lookup(search.shared_key(other)) == (SHARED_DISPROVEN, 0, 0)
    finally:
        table.close()


def test_a_proof_through_another_workers_subtree_is_verified_below_it() -> None:
    # the root itself comes from the table (worker 1 proved it): the verification opens it and
    # every imported position below, and checks each against every reply the net allows
    net, marking = position(["Wurm", "Ox"])
    table = SharedTable(slots=1 << 16, worker=1)
    try:
        publisher = AndOrSearch(net, "me")
        publisher.shared = table
        assert publisher.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
        consumer = AndOrSearch(net, "me")
        consumer.shared = SharedTable(table.name, 1 << 16, worker=0)
        result = consumer.prove(marking, max_nodes=2000, max_seconds=10)
        assert result.status == "proven" and result.verified is True
        assert result.verify["opened"] >= 1 and result.verify["added"] == 0
        assert _encode(result.root)[1] == []  # type: ignore[arg-type]  # no imported leaf left
        assert consumer.proof_line(result.root) == (result.line, result.responses)  # type: ignore[arg-type]
        consumer.shared.close()
    finally:
        table.close()


def test_a_reply_missing_from_another_workers_proof_breaks_it() -> None:
    # both workers' searches leave their Slay out (a pruned reply): worker 1 published a "proof" of
    # one Wurm's attack; worker 0's verification opens the imported positions, adds Slay where it
    # is missing, and the search resumed from there finds no proof
    net, marking = _against_slay(1)
    table = SharedTable(slots=1 << 16, worker=1)
    try:
        publisher = AndOrSearch(net, "me")
        publisher.responses = lambda *_: []  # type: ignore[method-assign]
        publisher.verify_proofs = False
        publisher.shared = table
        assert publisher.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
        consumer = AndOrSearch(net, "me")
        consumer.responses = lambda *_: []  # type: ignore[method-assign]
        consumer.shared = SharedTable(table.name, 1 << 16, worker=0)
        result = consumer.prove(marking, max_nodes=2000, max_seconds=10)
        assert consumer.shared.hits > 0
        assert result.status == "unproven" and result.verified is None  # (no win this turn)
        assert result.verify["opened"] >= 1 and result.verify["added"] >= 1 and result.verify["resumed"] >= 1
        consumer.shared.close()
    finally:
        table.close()


def test_an_imported_leaf_the_budget_leaves_closed_is_not_verified() -> None:
    net, marking = position(["Wurm", "Ox"])
    table = SharedTable(slots=1 << 16, worker=1)
    try:
        publisher = AndOrSearch(net, "me")
        publisher.shared = table
        assert publisher.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
        consumer = AndOrSearch(net, "me")
        consumer.shared = SharedTable(table.name, 1 << 16, worker=0)
        result = consumer.prove(marking, max_nodes=0, max_seconds=10)  # no expansion left to open it
        assert result.status == "proven" and result.verified is False and result.verify["opened"] == 0
        consumer.shared.close()
    finally:
        table.close()


class _Worker:
    """A worker's end of the pipe, answering "subtree" from a search run in this process."""

    def __init__(self, search: AndOrSearch) -> None:
        self.search = search
        self.reply: Any = None

    def send(self, message: Any) -> None:
        known = self.search._table.get(message[1])
        self.reply = ("subtree", _encode(known) if known is not None and known.proven else None)

    def poll(self, timeout: float) -> bool:
        return True

    def recv(self) -> Any:
        return self.reply


def test_the_parent_grafts_the_publishers_subtree_in_place_of_an_imported_leaf() -> None:
    net, marking = position(["Wurm", "Ox"])
    table = SharedTable(slots=1 << 16, worker=1)
    try:
        publisher = AndOrSearch(net, "me")
        publisher.shared = table
        assert publisher.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
        consumer = AndOrSearch(net, "me")
        consumer.verify_proofs = False  # an unverified proof keeps its imported leaves for the parent
        consumer.shared = SharedTable(table.name, 1 << 16, worker=0)
        result = consumer.prove(marking, max_nodes=2000, max_seconds=10)
        rows, imports = _encode(result.root)  # type: ignore[arg-type]
        assert imports and imports[0][2] == 1
        prover = ParallelProver(2, "portfolio", share=False)
        prover._conns = [None, _Worker(publisher)]
        assert prover._graft(rows, imports, {0, 1}) == len(imports)
        from deepdeck_examples.effect_graph.parallel import _decoded

        tree = _decoded(rows)
        whole = publisher.proof_line(publisher._root)  # type: ignore[arg-type]
        assert consumer.proof_line(tree) == whole and whole[0]
        consumer.shared.close()
    finally:
        table.close()


def test_four_workers_sharing_a_table_prove_and_report_it() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    prover = ParallelProver(4, "portfolio", share=True, slots=1 << 16)
    try:
        result = prover.prove(search, marking, max_nodes=2000, max_seconds=30)
        assert result.status == "proven" and result.line and prover.share
        assert result.verified is True  # every imported position checked by the winner too
        assert all(r.get("shared") is not None for r in prover.last if r.get("status") != "lost")
        # the line is whole: no leaf of the tree is another worker's proof left ungrafted
        assert search.proof_line(result.root) == (result.line, result.responses)  # type: ignore[arg-type]
    finally:
        prover.close()


def _two_publishers(table: SharedTable) -> tuple[Any, dict[str, float]]:
    """Three attackers against one blocker at 6 life, and a table where two other workers
    published: worker 1 a "proof" that took no block answer (two attackers are enough when they
    are never blocked), worker 2 the real proof's positions once all three attack. The positions
    of both meet: from two attackers declared, worker 1's pass and worker 2's third attacker are
    both proven in the table."""
    net, marking = position(["Wurm", "Ox", "Wurm"], their_life=6)
    pruned = AndOrSearch(net, "me")
    pruned.max_block_sets = 0
    pruned._natural_block_sets = lambda *_: []  # type: ignore[method-assign]
    pruned.verify_proofs = False
    pruned.shared = table
    assert pruned.prove(marking, max_nodes=4000, max_seconds=10).status == "proven"
    full = AndOrSearch(net, "me")
    assert full.prove(marking, max_nodes=4000, max_seconds=10).status == "proven"
    other = SharedTable(table.name, table.slots, worker=2)
    other.generation = table.generation
    for node in full._table.values():
        if node.proven and node.terminal is None and sum(v for k, v in node.marking.items() if k.startswith("atk:me:")) >= 3:
            other.publish(full.shared_key(node), SHARED_PROVEN, 0)
    other.close()
    return net, marking


def test_an_opened_leaf_that_falls_sends_the_check_down_the_proof_that_replaces_it() -> None:
    # the consumer's proof first runs through worker 1's pass; opened, it meets the blocks it never
    # answered and falls, while the root stays proven through worker 2's third attacker, a leaf
    # not opened yet. The check goes on down that branch: the proof is verified only once no
    # imported leaf is left in it and it answers every block
    table = SharedTable(slots=1 << 16, worker=1)
    try:
        net, marking = _two_publishers(table)
        consumer = AndOrSearch(net, "me")
        consumer.shared = SharedTable(table.name, 1 << 16, worker=0)
        result = consumer.prove(marking, max_nodes=4000, max_seconds=10)
        assert result.status == "proven" and result.root is not None
        assert result.verified is True
        assert _encode(result.root)[1] == [] and consumer.sound(result.root)
        assert consumer.imported_leaves(result.root) == []
        assert result.verify["moved"] >= 1  # the opened leaf fell under a root still proven
        mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
        assert mine.count("attack:me:Wurm") == 2 and "attack:me:Ox" in mine
        consumer.shared.close()
    finally:
        table.close()



class _Done:
    """A worker's end of the pipe that has answered a search with `reply`."""

    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply = reply
        self.job: Any = None

    def send(self, message: Any) -> None:
        if message[0] == "prove":
            self.job = message[1]["job"]  # the reply names the search it answers

    def recv(self) -> Any:
        return ("done", {**self.reply, "job": self.job})


def test_a_parallel_proof_with_an_imported_leaf_left_is_never_reported_verified(monkeypatch: Any) -> None:
    # a worker returns a proof that ends at a position another worker proved (an imported leaf
    # the verification never opened) and calls it verified: the parent does not
    net, marking = position(["Wurm", "Ox"])
    table = SharedTable(slots=1 << 16, worker=1)
    try:
        publisher = AndOrSearch(net, "me")
        publisher.shared = table
        assert publisher.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
        consumer = AndOrSearch(net, "me")
        consumer.verify_proofs = False  # its imported leaves stay closed
        consumer.shared = SharedTable(table.name, 1 << 16, worker=0)
        leaky = consumer.prove(marking, max_nodes=2000, max_seconds=10)
        consumer.shared.close()
        rows, imports = _encode(leaky.root)  # type: ignore[arg-type]
        assert imports
        checked = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
        assert checked.verified is True
        whole, none = _encode(checked.root)  # type: ignore[arg-type]
        assert none == []

        def reply(tree: Any, left: Any) -> dict[str, Any]:
            return {"status": "proven", "nodes": 1, "evaluations": 0, "seconds": 0.0, "tree": tree,
                    "imports": left, "verified": True, "verify": {"passes": 1}}

        search = AndOrSearch(net, "me")
        monkeypatch.setattr("deepdeck_examples.effect_graph.parallel.wait", lambda conns, timeout=None: list(conns))
        for answers, verified in (([reply(rows, imports), {"status": "budget"}], False),
                                  ([reply(list(rows), list(imports)), reply(whole, [])], True)):
            prover = ParallelProver(2, "portfolio", share=False)
            prover._processes, prover._conns, prover._net = [object()] * 2, [_Done(a) for a in answers], net
            prover._graft = lambda *_: 0  # type: ignore[method-assign]  # no worker left to ask for subtrees
            result = prover.prove(search, marking, max_nodes=2000, max_seconds=10)
            assert result.status == "proven" and result.root is not None
            assert result.verified is verified
            if verified:  # the verified proof wins over the other: sound, no imported leaf
                assert search.sound(result.root) and search.imported_leaves(result.root) == []
            prover._processes = []
    finally:
        table.close()
