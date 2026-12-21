"""The comparator's start of a step: a card the step shows in a player's hand that the start
held nowhere was drawn from the library's unnamed cards."""

from __future__ import annotations

from deepdeck_examples.effect_graph.comparator import complete_hidden
from deepdeck_examples.effect_graph.petri import build_petri_net

ISLAND = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
OX = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}


def test_a_card_shown_in_hand_was_among_the_unnamed_library_cards() -> None:
    net = build_petri_net([OX] * 10, [ISLAND] * 5 + [OX] * 5)
    start = {"lib:opponent": 2.0, "lib:opponent:Ox": 1.0}
    out = complete_hidden(net, start, {"hand:opponent": 1.0, "hand:opponent:Island": 1.0})
    assert out.get("lib:opponent:Island") == 1.0
    # one already named in the library, or no unnamed card left: nothing to add
    assert complete_hidden(net, start, {"hand:opponent:Ox": 1.0}) == start
    assert complete_hidden(net, {"lib:opponent": 1.0, "lib:opponent:Ox": 1.0},
                           {"hand:opponent:Island": 1.0}).get("lib:opponent:Island") is None
