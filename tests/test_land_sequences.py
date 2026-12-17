"""Land sequences (`effect_graph.sequences`): the chain dig → lands in hand → accelerator → names
payoff, read from the graph with no card names in the code, on the real IR of a Lands list."""

from __future__ import annotations

import json
import math
from pathlib import Path

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph import sequences as sq
from deepdeck_examples.effect_graph.lines import LineSearch, dig_laws

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]
LIST = {"Breeding Pool": 4, "Field of the Dead": 4, "Maze of Ith": 4, "Treasure Hunt": 4, "Wasteland": 4,
        "Boseiju, Who Endures": 3, "Exploration": 3, "Manabond": 3, "Misty Rainforest": 3, "Mystic Sanctuary": 3,
        "Thespian's Stage": 3, "Winding Way": 3, "Dark Depths": 2, "Life from the Loam": 2, "Mulch": 2,
        "Summer Bloom": 2, "Forest": 1, "Ghost Quarter": 1, "Haunted Fengraf": 1, "Hedge Maze": 1, "Island": 1,
        "Mistrise Village": 1, "Vesuva": 1}


def search():
    deck = [{"name": n, **{k: v for k, v in IR[n].items() if v is not None}} for n, k in LIST.items() for _ in range(k)]
    deck += [{"name": f"Filler {i}", "typeLine": "Sorcery", "manaCost": "{1}{U}", "rules": []} for i in range(5)]
    return LineSearch(build_effect_graph(deck), "me", horizon=6, definitions=deck)


def test_roles_and_chain_come_from_the_graph():
    s = search()
    roles = sq.roles(s)
    assert {"Manabond", "Exploration", "Summer Bloom"} <= set(roles["accelerators"])
    assert {"Treasure Hunt", "Mulch", "Winding Way"} <= set(roles["diggers"])
    assert roles["payoff"] == ["Field of the Dead"] and roles["rebuy"] == ["Mystic Sanctuary"]
    chain = sq.chain(s, dig_laws(s))
    assert any(line.startswith("Treasure Hunt → +") for line in chain)
    assert any("every land in hand onto the battlefield" in line for line in chain)
    assert any("7 different names → Field of the Dead active" in line for line in chain)


def test_field_needs_the_accelerators_and_an_early_hand_does_not_make_it_turn_three():
    s = search()
    base = sq.shuffles(s, 600)
    curve = sq.curve(sq.payoff_turns(s, base), 6)
    assert curve[1] < 0.05 and 0.1 < curve[3] < curve[4] < curve[5]
    # one land a turn: seven lands, so seven names, never before turn 7
    assert sq.curve(sq.payoff_turns(s, sq.without(base, sq.roles(s)["accelerators"])), 6) == [0.0] * 6
    held = sq.curve(sq.payoff_turns(s, sq.given_hand(s, ["Manabond", "Treasure Hunt"], 400)), 6)
    assert held[2] < 0.2  # the user's "turn 2 or 3 with both" does not hold: names and lands lag


def test_opening_odds_are_exact():
    one = sq.opening_odds({"A": 4}, [["A"]], 60)
    assert math.isclose(one, 1 - math.comb(56, 7) / math.comb(60, 7))
    two = sq.opening_odds({"A": 3, "B": 4}, [["A"], ["B"]], 61)
    assert 0.1 < two < 0.12  # Manabond and Treasure Hunt on the user's list: 11.1%


def test_hand_size_finisher_guard_and_uncounterable_mana_are_read_from_the_graph():
    funny = dict(LIST, **{"Spiraling Embers": 1, "Reliquary Tower": 3, "Gamble": 4, "Lightning Storm": 2,
                          "Boseiju, Who Shelters All": 3})
    deck = [{"name": n, **{k: v for k, v in IR[n].items() if v is not None}} for n, k in funny.items() for _ in range(k)]
    s = LineSearch(build_effect_graph(deck), "me", horizon=8, definitions=deck)
    assert sq.hand_finishers(s) == ["Spiraling Embers"]  # Lightning Storm's land-discard ability is not in the IR
    assert sq.hand_guards(s) == ["Reliquary Tower"]
    protects = {(e.get("provenance") or {}).get("card") for e in s.graph["edges"] if e["type"] == "protects"}
    assert "Boseiju, Who Shelters All" in protects
    turns = sq.hand_kill_turns(s, sq.shuffles(s, 300), mulligan_for=["Treasure Hunt"], max_mulligans=2)
    assert sq.curve(turns, 8)[3] < 0.05  # twenty cards in hand is far off: one Embers is no plan by turn 4


def test_the_names_payoff_army_is_a_late_win_path():
    s = search()
    assert sq.payoff_token_power(s) == 2  # Field of the Dead's Zombie, read from the graph
    base = sq.shuffles(s, 400)
    win = sq.curve(sq.army_kill_turns(s, base), 6)
    field = sq.curve(sq.payoff_turns(s, base), 6)
    assert win[3] == 0.0 and win[5] < field[5]  # tokens need a turn to attack and ten hits to kill
    from deepdeck_examples.dependency import army_paths
    copies = dict(s.deck.copies)
    path = army_paths(s, copies, 0, s.deck.size)[0]
    assert path.kind == "army" and path.roles[0].label == "Field of the Dead" and len(path.win) == 10
