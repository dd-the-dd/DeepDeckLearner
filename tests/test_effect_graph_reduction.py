"""Search reductions of Playbook v3.1: the expectimax's transposition table and the partial-order
reduction (sleep sets on my moves that commute) give the same proof or value with fewer nodes."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Expectimax
from deepdeck_examples.effect_graph.petri import (
    Guard,
    PetriNet,
    Transition,
    Unless,
    build_petri_net,
    const,
    initial_marking,
    tokens,
)
from deepdeck_examples.effect_graph.reduction import Commutation


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, ELK, BEAR = creature("Wurm", 5, 5), creature("Ox", 4, 4), creature("Elk", 3, 3), creature("Bear", 2, 2)


def attack_position(their_life: int) -> tuple[Any, dict[str, float]]:
    """Three kinds of attackers (two Elks) against one Bear, in the declare-attackers step."""
    net = build_petri_net([WURM, OX, ELK, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="declareAttackers", life=20)
    marking.update({"bf:me:Wurm": 1, "bf:me:Ox": 1, "bf:me:Elk": 2, "creatures:me": 4, "perms:me": 4, "attacks:me": 4,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "startLife:opponent": their_life})
    return net, marking


# -- commuting on the arcs ------------------------------------------------------------------------


def toy_net() -> PetriNet:
    net = PetriNet(["me", "opponent"])
    for t in [
        Transition("a", "attack", "me", inputs=[("x", const(1)), ("pool", const(1))], outputs=[("y", const(1))]),
        Transition("b", "attack", "me", inputs=[("z", const(1)), ("pool", const(1))], outputs=[("w", const(1))]),
        Transition("reads_y", "attack", "me", inputs=[("z", const(1))], reads=[("y", const(1))]),
        Transition("guarded", "attack", "me", inputs=[("z", const(1))], guards=[Guard("y", "<=", const(0))]),
        Transition("inhibited", "attack", "me", inputs=[("z", Unless("y", const(1)))]),
        Transition("scaled", "attack", "me", inputs=[("z", const(1))], outputs=[("w", tokens("y"))]),
        Transition("resets_y", "attack", "me", inputs=[("z", const(1))], resets=["y"]),
        Transition("gives_pool", "attack", "me", inputs=[("z", const(1))], outputs=[("pool", const(1))]),
        Transition("loops_pool", "attack", "me", inputs=[("z", const(1)), ("pool", const(1))],
                   outputs=[("pool", const(1))]),
    ]:
        net.add(t)
    return net


def commute(net: PetriNet, a: str, b: str, marking: dict[str, float]) -> bool:
    return Commutation(net).commute([a], [b], marking, net.fire(marking, a), net.fire(marking, b))


def test_moves_on_separate_places_commute_while_a_shared_pool_holds_enough_for_both() -> None:
    net = toy_net()
    assert commute(net, "a", "b", {"x": 1, "z": 1, "pool": 2})
    assert not commute(net, "a", "b", {"x": 1, "z": 1, "pool": 1})  # one disables the other
    assert commute(net, "a", "gives_pool", {"x": 1, "z": 1, "pool": 1})  # tokens added never disable
    assert not commute(net, "a", "loops_pool", {"x": 1, "z": 1, "pool": 1})  # takes and gives back the pool


def test_a_move_writing_what_the_other_reads_or_overwriting_it_is_dependent() -> None:
    net = toy_net()
    for other, y in (("reads_y", 1), ("guarded", 0), ("inhibited", 0), ("scaled", 1), ("resets_y", 1)):
        marking = {"x": 1, "z": 1, "pool": 2, "y": y}
        assert not commute(net, "a", other, marking), other
        assert not commute(net, other, "a", marking), other


def test_an_unknown_arc_expression_makes_a_move_dependent() -> None:
    net = toy_net()
    net.add(Transition("odd", "attack", "me", inputs=[("z", const(1))], outputs=[("w", const(1))]))
    net.transitions["odd"].outputs = [("w", object())]  # type: ignore[list-item]
    assert not Commutation(net).commute(["a"], ["odd"], {}, {}, {})


# -- the searches ---------------------------------------------------------------------------------


def prove(net: Any, marking: dict[str, float], reduce: bool) -> tuple[Any, AndOrSearch]:
    search = AndOrSearch(net, "me")
    search.reduce = reduce
    return search.prove(marking, max_nodes=20000, max_seconds=60), search


def edges(search: AndOrSearch) -> int:
    return sum(len(node.children or []) for node in search._table.values())


def test_the_reduced_proof_search_proves_the_same_lethal_attack() -> None:
    net, marking = attack_position(their_life=9)
    plain, _ = prove(net, marking, reduce=False)
    reduced, _ = prove(net, marking, reduce=True)
    assert plain.status == reduced.status == "proven"
    assert [steps for steps, side in reduced.line if side == "me"] == [steps for steps, side in plain.line if side == "me"]


def test_the_reduced_proof_search_disproves_what_the_full_one_disproves_on_fewer_edges() -> None:
    net, marking = attack_position(their_life=12)
    plain, plain_search = prove(net, marking, reduce=False)
    reduced, search = prove(net, marking, reduce=True)
    assert plain.status == reduced.status == "disproven"
    assert search.my_moves.skipped > 0 and plain_search.my_moves.skipped == 0
    # the table already merged the two orders: sleep sets save edges, not positions (and a
    # position reached with two sleep sets is two nodes, which is why the reduction is off)
    assert edges(search) < edges(plain_search)


def expectimax(net: Any, marking: dict[str, float], *, reduce: bool, transpositions: bool) -> Any:
    search = AndOrSearch(net, "me")
    search.reduce = reduce
    return Expectimax(search, transpositions=transpositions).run(marking, depth=2, max_seconds=120,
                                                                 max_nodes=200000)


def test_the_expectimax_values_every_root_move_the_same_with_fewer_nodes() -> None:
    net, marking = attack_position(their_life=12)
    plain = expectimax(net, marking, reduce=False, transpositions=False)
    assert plain.status == "done"
    values = {m["move"]: m["value"] for m in plain.moves}
    for reduce, transpositions in ((False, True), (True, False), (True, True)):
        result = expectimax(net, marking, reduce=reduce, transpositions=transpositions)
        assert result.status == "done"
        assert {m["move"]: m["value"] for m in result.moves} == values, (reduce, transpositions)
        assert result.nodes < plain.nodes, (reduce, transpositions)
    assert expectimax(net, marking, reduce=False, transpositions=True).transpositions > 0


def test_a_value_cut_by_the_budget_is_not_kept() -> None:
    net, marking = attack_position(their_life=12)
    cut = Expectimax(AndOrSearch(net, "me"))
    assert cut.run(marking, depth=2, max_seconds=120, max_nodes=20).status == "budget"
    full = Expectimax(AndOrSearch(net, "me"))
    assert full.run(marking, depth=2, max_seconds=120, max_nodes=200000).status == "done"
    # what the cut run kept was computed before the cut: the full run gives each the same value
    assert cut.table and len(cut.table) < len(full.table)
    assert all(full.table.get(key) == value for key, value in cut.table.items())
