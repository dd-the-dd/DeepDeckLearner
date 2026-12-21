"""The division of combat damage among several blockers (CR 510.1c) is one move of the search:
a set of assignments in one canonical order, never one move per assignment with the opponent
answering in between, and only among the blockers of that attacker kind."""

from __future__ import annotations

from itertools import product
from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


SOLDIER, OTHER = creature("Soldier", 3, 3), creature("Other", 2, 2)
WALLS = [creature(name, 0, 2) for name in ("Ash", "Birch", "Cedar", "Dogwood", "Elm")]


def at_assignment() -> tuple[Any, dict[str, float]]:
    """Three Soldiers attack with another creature; three blockers each block a Soldier, a fourth
    joins one of those blocks, a fifth blocks the other attacker: my priority in declare blockers."""
    net = build_petri_net([SOLDIER, OTHER], WALLS)
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking["bf:me:Soldier"], marking["bf:me:Other"] = 3, 1
    for wall in WALLS:
        marking[f"bf:opponent:{wall['name']}"] = 1
    marking["creatures:me"] = marking["perms:me"] = marking["attacks:me"] = 4
    marking["creatures:opponent"] = marking["perms:opponent"] = 5
    marking["startLife:opponent"] = 20
    for _ in range(3):
        marking = net.fire(marking, "attack:me:Soldier")
    marking = net.settle(net.fire(net.fire(marking, "attack:me:Other"), "pass:me:declareAttackers"))
    for t in ("block:me:Soldier:opponent:Ash", "block:me:Soldier:opponent:Birch", "block:me:Soldier:opponent:Cedar",
              "block:me:Soldier:opponent:Dogwood#help", "block:me:Other:opponent:Elm"):
        marking = net.fire(marking, t)
    return net, net.settle(marking)


def assignment_moves(search: AndOrSearch, marking: dict[str, float]) -> list[tuple[str, ...]]:
    return [tuple(s.transition for s in steps) for steps, _ in search.my_children(Node(marking, mine=True))
            if any(search.net.transitions[s.transition].kind == "assign" for s in steps)]


def test_the_assignments_are_one_move_per_distinct_set() -> None:
    net, marking = at_assignment()
    search = AndOrSearch(net, "me")
    moves = assignment_moves(search, marking)
    # each of the Soldiers' four blockers takes lethal damage, the rest, or nothing: 3^4 - 1 sets
    sets = sum(1 for choice in product(("", "lethal", "rest"), repeat=4) if any(choice))
    assert 0 < len(moves) <= sets
    assert len(set(moves)) == len(moves)
    for steps in moves:
        assert all(net.transitions[t].kind == "assign" for t in steps)
        assert list(steps) == sorted(steps)  # one canonical order
    full = ("assign:me:Soldier:opponent:Ash:lethal", "assign:me:Soldier:opponent:Birch:lethal",
            "assign:me:Soldier:opponent:Cedar:lethal", "assign:me:Soldier:opponent:Dogwood:lethal")
    assert full in moves  # a whole division in one move, no opponent node in between


def test_no_assignment_to_a_blocker_of_another_attacker_kind() -> None:
    net, marking = at_assignment()
    moves = assignment_moves(AndOrSearch(net, "me"), marking)
    assert moves and not any("opponent:Elm" in t for steps in moves for t in steps)
    assert not net.enabled(marking, net.transitions["assign:me:Soldier:opponent:Elm:lethal"])


def test_a_division_made_is_not_offered_again() -> None:
    net, marking = at_assignment()
    search = AndOrSearch(net, "me")
    steps, child = next((steps, child) for steps, child in search.my_children(Node(marking, mine=True))
                        if steps[0].transition == "assign:me:Soldier:opponent:Ash:lethal")
    assert not child.mine  # the opponent answers once the whole division is made
    passed = next(node for answer, node in search.their_children(child, Landmarks(), frozenset()) if not answer)
    assert assignment_moves(search, passed.marking) == []
