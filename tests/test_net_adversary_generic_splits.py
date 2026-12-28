"""The search pays a generic cost greedily first: a move paying it with one colour first
(`@gen:`) is another payment of its base move, held back until the greedy payments lose. A
proof may go through it, and a disproof has tried it."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.proof_tree import Node


def _bolt(name: str, cost: str, draws: bool = False) -> dict[str, Any]:
    draw = [{"kind": "drawCards", "count": {"kind": "integer", "value": 1},
             "player": {"kind": "controllerOf", "object": {"kind": "self"}}}] if draws else []
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}, *draw]}]}


BIG, BLUE = _bolt("Big Bolt", "{1}{R}", draws=True), _bolt("Blue Bolt", "{U}")
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}", "power": "2", "toughness": "2", "rules": []}


def _position(their_life: int) -> tuple[Any, dict[str, float]]:
    # R, U and B floating, the blue Bolt known on top of the library: Big Bolt draws it. Its {1}
    # paid greedily takes the U (WUBRG on the U/B tie), and the blue Bolt has no blue left; paid
    # with the B first, both Bolts are cast
    net = build_petri_net([BIG, BLUE], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"mana:me": 3, "mana:me:R": 1, "mana:me:U": 1, "mana:me:B": 1, "hand:me:Big Bolt": 1,
                    "hand:me": 1, "lib:me": 1, "lib:me:Blue Bolt": 1, "top:me:1:Blue Bolt": 1, "known:me": 1,
                    "startLife:opponent": their_life})
    return net, marking


def test_the_greedy_payment_comes_first_and_the_splits_are_held_back() -> None:
    net, marking = _position(6)
    search = AndOrSearch(net, "me")
    big = next(t for t in net.transitions.values() if t.id.startswith("cast:me:Big Bolt") and "@gen:" not in t.id)
    split = net.transitions[f"{big.id}@gen:B"]
    settled = search.my_moves.settle(marking)
    moves = search.my_moves.moves(settled, choices=[big, split], forced=False, greedy_only=True)
    assert [steps[-1].transition for steps, _ in moves] == [big.id] and search.my_moves.held_back
    every = search.my_moves.moves(settled, choices=[big, split], forced=False)
    assert {steps[-1].transition for steps, _ in every} == {big.id, split.id}


def test_a_proof_through_a_split_is_found() -> None:
    net, marking = _position(6)
    search = AndOrSearch(net, "me")
    result = search.prove(marking, max_nodes=5000, max_seconds=20)
    assert result.status == "proven"
    assert any("@gen:B" in s.transition for steps, side in result.line if side == "me" for s in steps)


def test_a_node_disproven_on_the_greedy_payments_tries_the_splits() -> None:
    net, marking = _position(6)
    search = AndOrSearch(net, "me")
    node = Node(search.my_moves.settle(marking), mine=True)

    def casts() -> set[str]:
        return {steps[-1].transition for steps, _ in node.children or [] if "Big Bolt" in steps[-1].transition}

    search._expand(node, frozenset(), False)
    assert node.held and casts() and not any("@gen:" in t for t in casts())
    search._expand(node, frozenset(), False)  # every child disproven: expanded again
    assert not node.held and any("@gen:" in t for t in casts())


def test_the_opponent_s_splits_are_answers_at_once() -> None:
    # at an opponent's node every reply is refuted before it counts as mine: their splits are
    # searched up front, never held back
    net = build_petri_net([BEAR], [BIG, BLUE])
    marking = initial_marking(net, active="opponent", step="main1", life=20)
    marking.update({"mana:opponent": 3, "mana:opponent:R": 1, "mana:opponent:U": 1, "mana:opponent:B": 1,
                    "hand:opponent:Big Bolt": 1, "hand:opponent": 1})
    search = AndOrSearch(net, "me")
    big = [t for t in net.transitions.values() if t.id.startswith("cast:opponent:Big Bolt")]
    replies = {steps[-1].transition for steps, _ in search.their_moves.moves(marking, choices=big, forced=False)}
    assert any("@gen:B" in r for r in replies) and any("@gen:" not in r for r in replies)


def test_two_moves_that_reach_one_position_are_one_child() -> None:
    # R and R floating: the greedy payment spends an R on the {1}, as the split paying it with R
    # first does: one position, so one move and one child
    from deepdeck_examples.effect_graph.adversarial import Node
    from deepdeck_examples.effect_graph.search import marking_key

    net = build_petri_net([_bolt("Red Bolt", "{1}{R}")], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"mana:me": 2, "mana:me:R": 2, "hand:me:Red Bolt": 1, "hand:me": 1})
    search = AndOrSearch(net, "me")
    node = Node(search.all_my_moves.settle(marking), mine=True)
    bolts = [(steps, child) for steps, child in search.all_my_moves.moves(node.marking)
             if steps[-1].transition.startswith("cast:me:Red Bolt")]
    first: dict[Any, Any] = {}
    for steps, child in bolts:
        first.setdefault(marking_key(child), steps)
    paid = next(t for t in net.transitions.payments(net.transitions["cast:me:Red Bolt"])
                if t.id.endswith("@gen:R"))
    assert net.enabled(node.marking, paid) and len(first) == len(bolts)
    children = [(steps, child) for steps, child in search.my_children(node, every=True)
                if steps[-1].transition.startswith("cast:me:Red Bolt")]
    assert [steps for steps, _ in children] == list(first.values())
    assert len({marking_key(child.marking) for _, child in children}) == len(children)
