"""A node with only cycles left stays cut for the rest of the proof search (`Node.loops`, `Node.cut`)."""

from __future__ import annotations

from test_net_adversary import _link, position

from deepdeck_examples.effect_graph.adversarial import INF, AndOrSearch, Node
from deepdeck_examples.effect_graph.petri import Transition, const
from deepdeck_examples.effect_graph.search import marking_key

PENDING = "trig:me:Chime:0"


class DeadPlacesLeftOut(AndOrSearch):
    """A transposition key without a place no outcome reads (the pending trigger's): the position
    with the trigger pending and the one after it is declined and the opponent passes are one."""

    def _live_key(self, node: Node) -> tuple[tuple[str, float], ...]:
        return marking_key({p: v for p, v in node.marking.items() if p != PENDING})


def test_a_declined_trigger_back_to_its_own_position_ends_the_search() -> None:
    net, marking = position(["Wurm"], their_life=20)
    # a trigger whose only move is to decline it: it takes the token and makes nothing
    net.add(Transition("trigger:me:Chime:0:declined", "trigger", "me", "Chime", "Chime trigger declined",
                       inputs=[(PENDING, const(1))]))
    search = DeadPlacesLeftOut(net, "me")
    descents = 0
    most_proving = search._most_proving

    def counted(node: Node, on_path: set[int]) -> Node | None:
        nonlocal descents
        descents += 1
        return most_proving(node, on_path)

    search._most_proving = counted  # type: ignore[method-assign]
    result = search.prove({**marking, PENDING: 1.0}, max_nodes=10_000, max_seconds=30)
    assert result.status in {"proven", "disproven", "unproven"}  # (a disproof through the cut is unproven)
    assert descents <= 20 * max(1, result.nodes)  # a few steps down per expansion, not a loop


def test_a_cut_node_keeps_its_numbers_until_a_child_proves_it() -> None:
    net, _ = position(["Wurm"], their_life=20)
    search = AndOrSearch(net, "me")
    search.propagated = 0
    root, answer = Node({}, mine=True), Node({}, mine=False)
    _link(root, answer)
    _link(answer, root)  # the opponent's only answer leads back
    answer.loops = frozenset({id(root)})  # found with only the cycle left
    root.pn, root.dn = 3.0, 1.0
    search._propagate(answer)
    assert (answer.pn, answer.dn) == (INF, 0.0) and answer.cut  # not recomputed from the cycle
    assert root.disproven and root.cut  # a disproof through the cut: no proof of the loss
    won = Node({}, mine=True, pn=0.0, dn=INF)
    answer.children = [((), won)]  # another answer found since: it loses
    won.parents.append(answer)
    search._propagate(answer)
    assert answer.proven and not answer.cut
