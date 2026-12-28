"""Of the numbers a move may choose (an X), those that change something in kind come first; the others
are postponed, never dropped (`relevant`)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.relevant import family, postponed

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
X = {"kind": "decisionResult", "decisionId": "xValue"}


def _spell(name: str, cost: str, *effects: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": cost,
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects)}]}


DRAIN = _spell("Drain", "{X}{R}", {"kind": "loseLife", "amount": X, "player": {"kind": "opponentsOf", "player": ME}})
SMALL = _spell("Small", "{1}{R}", {"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": ME})
WOLF = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3", "toughness": "3", "rules": []}


def _first(mana: int, hand: tuple[str, ...], life: int = 20, taxes: tuple[int, ...] = ()) -> tuple[list[int], list[int]]:
    """The numbers of Drain that come first, and those postponed."""
    net = build_petri_net([DRAIN, SMALL], [WOLF])
    mover = AndOrSearch(net, "me").all_my_moves
    marking = initial_marking(net, active="me", step="main1", life=life)
    marking.update({f"hand:me:{name}": 1 for name in hand})
    marking.update({"hand:me": len(hand), "mana:me": mana, "mana:me:R": mana})
    moves = [((steps[-1].transition,), after) for steps, after in mover.moves(marking, greedy_only=True)
             if steps[-1].transition.startswith("cast:me:Drain")]
    late = postponed(mover, moves, taxes)
    number = [family(names)[1] for names, _ in moves]
    return sorted(n for i, n in enumerate(number) if i not in late), sorted(number[i] for i in late)


def test_the_least_the_most_and_what_leaves_mana_for_another_card() -> None:
    # 8 mana: X = 5 still leaves the two of the other card; X = 1 is the first that takes life
    first, late = _first(8, ("Drain", "Small"))
    assert first == [0, 1, 5, 7] and late == [2, 3, 4, 6]


def test_with_nothing_else_to_pay_only_what_changes_in_kind_is_left() -> None:
    assert _first(8, ("Drain",)) == ([0, 1, 7], [2, 3, 4, 5, 6])


def test_the_tax_of_a_soft_counterspell_is_a_level_of_mana() -> None:
    assert _first(8, ("Drain",), taxes=(3,))[0] == [0, 1, 4, 7]


def test_the_least_number_that_wins_comes_first() -> None:
    first, _ = _first(8, ("Drain",), life=4)
    assert 4 in first and 3 not in first


def test_a_family_is_its_moves_without_their_numbers() -> None:
    assert family(("land:me:Peak", "cast:me:Drain:n4@Wolf")) == (("land:me:Peak", "cast:me:Drain:n@Wolf"), 4)
    assert family(("cast:me:Small",)) == (("cast:me:Small",), -1)


def test_the_best_score_so_far_is_never_postponed() -> None:
    net = build_petri_net([DRAIN], [WOLF])
    mover = AndOrSearch(net, "me").all_my_moves
    marking = {**initial_marking(net, active="me", step="main1", life=20),
               "hand:me:Drain": 1, "hand:me": 1, "mana:me": 8, "mana:me:R": 8}
    moves = [((steps[-1].transition,), after) for steps, after in mover.moves(marking, greedy_only=True)]
    at = next(i for i, (names, _) in enumerate(moves) if family(names)[1] == 3)
    assert at in postponed(mover, moves)
    assert at not in postponed(mover, moves, values=[float(i == at) for i in range(len(moves))])
