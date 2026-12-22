"""The search pays a generic cost greedily first: a move paying it with one colour first
(`@gen:`) is another payment of its base move, held back until the greedy payments lose. A
proof may go through it, and a disproof has tried it."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking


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


def _casts(search: AndOrSearch) -> set[str]:
    return {s.transition for node in search._table.values() if node.mine
            for steps, _ in node.children for s in steps if s.transition.startswith("cast:me:Big Bolt")}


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


def test_a_disproof_has_tried_the_splits() -> None:
    net, marking = _position(7)  # two Bolts deal 6: out of reach whatever pays
    search = AndOrSearch(net, "me")
    assert search.prove(marking, max_nodes=5000, max_seconds=20).status == "unproven"  # (no win this turn: a later one may)
    assert any("@gen:" in t for t in _casts(search))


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
    # three R floating: the greedy payment spends an R on the {1}, as the split paying it with R
    # first does, and an R is left: two moves, one position, one child (the first of them in the moves' order)
    from deepdeck_examples.effect_graph.adversarial import Node
    from deepdeck_examples.effect_graph.search import marking_key

    net = build_petri_net([_bolt("Red Bolt", "{1}{R}")], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"mana:me": 3, "mana:me:R": 3, "hand:me:Red Bolt": 1, "hand:me": 1})
    search = AndOrSearch(net, "me")
    node = Node(search.all_my_moves.settle(marking), mine=True)
    bolts = [(steps, child) for steps, child in search.all_my_moves.moves(node.marking)
             if steps[-1].transition.startswith("cast:me:Red Bolt")]
    first: dict[Any, Any] = {}
    for steps, child in bolts:
        first.setdefault(marking_key(child), steps)
    assert any("@gen:R" in steps[-1].transition for steps, _ in bolts) and len(first) < len(bolts)
    children = [(steps, child) for steps, child in search.my_children(node, every=True)
                if steps[-1].transition.startswith("cast:me:Red Bolt")]
    assert [steps for steps, _ in children] == list(first.values())
    assert len({marking_key(child.marking) for _, child in children}) == len(children)


LANDS = [{"name": name, "typeLine": "Land", "manaCost": "", "rules": [{
    "kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
    "effects": [{"kind": "addMana", "mana": mana, "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    for name, mana in (("Peak", "{R}"), ("Lagoon", "{U}"), ("Fen", "{B}"))]


def _every_split(self: Any, marking: Any, t: Any, payments: Any, emptied: Any) -> Any:
    """`Mover._colour_matters` as it was before: every payment of every colour split."""
    return payments


def _lands(their_life: int, *lands: str) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([BIG, BLUE, *LANDS], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me:Big Bolt": 1, "hand:me:Blue Bolt": 1, "hand:me": 2, "startLife:opponent": their_life})
    for land in lands:
        marking[f"bf:me:{land}"] = marking.get(f"bf:me:{land}", 0) + 1
    return net, marking


def test_a_payment_that_empties_the_pool_has_no_colour_choice(monkeypatch: Any) -> None:
    # Big Bolt costs {1}{R}: with a Peak and another land tapped for it nothing is left, whichever
    # colour is said to go first. The splits are no moves of their own, and no position is lost
    from deepdeck_examples.effect_graph.mover import Mover
    from deepdeck_examples.effect_graph.search import marking_key

    net, marking = _lands(6, "Peak", "Peak", "Lagoon", "Fen")
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    settled = net.settle(marking)
    after = mover.moves(settled)
    monkeypatch.setattr(Mover, "_colour_matters", _every_split)
    before = mover.moves(settled)
    assert any("@gen:" in steps[-1].transition for steps, _ in before)
    assert not any("@gen:" in steps[-1].transition for steps, _ in after)
    assert list(dict.fromkeys(marking_key(m) for _, m in after)) == list(dict.fromkeys(marking_key(m) for _, m in before))


def test_a_payment_that_leaves_mana_keeps_its_colour_choices() -> None:
    net, marking = _position(6)  # R, U and B floating: one is left after Big Bolt
    search = AndOrSearch(net, "me")
    moves = search.all_my_moves.moves(net.settle(marking))
    left = {steps[-1].transition.split("@gen:")[-1]: {c for c in "RUB" if m.get(f"mana:me:{c}")}
            for steps, m in moves if "@gen:" in steps[-1].transition}
    assert left == {"U": {"B"}, "B": {"U"}}


def test_a_payment_its_base_move_did_not_list_is_kept() -> None:
    from deepdeck_examples.effect_graph.mover import Mover
    from deepdeck_examples.effect_graph.search import Step

    net, marking = _lands(6, "Peak", "Lagoon", "Fen")
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    base = next(t for t in net.transitions.values() if t.id.startswith("cast:me:Big Bolt") and "@gen:" not in t.id)
    split = net.transitions[f"{base.id}@gen:B"]
    every = mover.payments(net.settle(marking), base)
    assert len(every) == 2  # the Peak with the Lagoon, or with the Fen
    emptied: dict[str, set[tuple[str, ...]]] = {}
    mover._colour_matters(marking, base, every[:1], emptied)
    other = [Step(s.transition) for s in every[1]]
    assert mover._colour_matters(marking, split, [every[0], other], emptied) == [other]


@pytest.mark.parametrize(("position", "life", "status"), [
    ("floating", 6, "proven"), ("floating", 7, "unproven"), ("lands", 6, "proven"), ("lands", 7, "unproven"),
    ("short", 6, "unproven")])
def test_the_proof_status_is_the_same_as_with_every_split(monkeypatch: Any, position: str, life: int,
                                                          status: str) -> None:
    from deepdeck_examples.effect_graph.mover import Mover

    net, marking = _position(life) if position == "floating" else \
        _lands(life, *(("Peak", "Lagoon", "Fen") if position == "lands" else ("Peak", "Lagoon")))
    assert AndOrSearch(net, "me").prove(marking, max_nodes=5000, max_seconds=20).status == status
    monkeypatch.setattr(Mover, "_colour_matters", _every_split)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=5000, max_seconds=20).status == status
