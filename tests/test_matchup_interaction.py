"""Interaction valued by the matchup: land denial, attack taxes, counters, timing and exchanges (from the IR)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.interaction import (
    Use,
    banked,
    denials_of,
    exchange,
    invested,
    pitch_fodder,
    pitch_note,
    pitch_odds,
    taxes_of,
    use_of,
)
from deepdeck_examples.effect_graph.lethal import EARLY_TURNS
from deepdeck_examples.effect_graph.line_odds import ZERO
from deepdeck_examples.effect_graph.lines import run_lines
from deepdeck_examples.effect_graph.matchup_report import Side, answering, build_side, timed_removed

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]
SAMPLES = 400


def counted(counts: dict[str, int], filler: str) -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (60 - len(cards))


def side(key: str, counts: dict[str, int], filler: str, play: bool) -> Side:
    cards = counted(counts, filler)
    graph = build_effect_graph(cards)
    search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), on_the_play=play, samples=SAMPLES)
    return build_side(key, search, lines, cards, samples=SAMPLES)


def profile(name: str) -> dict[str, Any]:
    graph = build_effect_graph([CARDS[name]])
    return dict(next(c["profile"] for c in graph["cards"] if c["name"] == name))


def result(me: Side, them: Side, card: str, kind: str) -> Any:
    return next(r for r in answering(me, them)[card].results if r.kind == kind)


def value(r: Any) -> float:
    return float(r.as_dict()["value"])


# -- reading the IR ------------------------------------------------------------------------------------


def test_land_denial_and_attack_tax_are_read_from_the_ir() -> None:
    (waste,) = denials_of(CARDS["Wasteland"])
    assert waste.replacement is None and waste.free
    (quarter,) = denials_of(CARDS["Ghost Quarter"])
    assert quarter.replacement is not None  # its controller may search for a basic land
    assert denials_of(CARDS["Lightning Bolt"]) == [] and denials_of(CARDS["Dismember"]) == []
    (maze,) = taxes_of(CARDS["Maze of Ith"])
    assert maze.card == "Maze of Ith"
    assert taxes_of(CARDS["Wasteland"]) == [] and taxes_of(CARDS["Orcish Bowmasters"]) == []


def test_pitch_counters_cost_two_cards_and_no_mana() -> None:
    force = use_of(CARDS["Force of Will"], profile("Force of Will"))
    assert force is not None and force.mana_total == 0 and force.cards == 2
    daze = use_of(CARDS["Daze"], profile("Daze"))
    assert daze is not None and daze.mana_total == 0 and daze.cards == 1
    bolt = use_of(CARDS["Lightning Bolt"], profile("Lightning Bolt"))
    assert bolt is not None and bolt.mana_total == 1 and bolt.cards == 1
    otawara = use_of(CARDS["Otawara, Soaring City"], profile("Otawara, Soaring City"))
    assert otawara is not None and otawara.from_hand and otawara.mana_total == 4
    maze = use_of(CARDS["Maze of Ith"], profile("Maze of Ith"))
    assert maze is not None and maze.land and maze.cards == 0  # it stays and repeats


def test_value_banked_on_entering_is_not_taken_by_a_removal() -> None:
    assert banked(CARDS["Atraxa, Grand Unifier"]) >= 3  # ten looked at, one card per type
    assert banked(CARDS["Griselbrand"]) == 0  # its draw is an activation: still to come
    assert banked(CARDS["Thought-Knot Seer"]) == 0  # took a card, but gives one back when it leaves


# -- the three families on fixture decks ---------------------------------------------------------------------


NONBASIC_FEW_LANDS = {"Show and Tell": 4, "Griselbrand": 4, "Volcanic Island": 4, "Underground Sea": 4,
                      "Ancient Tomb": 4}
BASICS_MANY_LANDS = {"Show and Tell": 4, "Griselbrand": 4, "Island": 20}


@pytest.fixture(scope="module")
def denial_sides() -> dict[str, Side]:
    me = side("me", {"Wasteland": 4, "Ghost Quarter": 4}, "Island", True)
    return {"me": me, "few": side("opponent", NONBASIC_FEW_LANDS, "Brainstorm", False),
            "basics": side("opponent", BASICS_MANY_LANDS, "Brainstorm", False)}


def test_land_denial_is_worth_more_against_few_nonbasic_lands(denial_sides: dict[str, Side]) -> None:
    me = denial_sides["me"]
    few = result(me, denial_sides["few"], "Wasteland", "denial")
    basics = result(me, denial_sides["basics"], "Wasteland", "denial")
    assert value(few) > 2 * value(basics) and value(few) > 0.05
    assert "12 of their 12 lands are legal targets" in few.text
    assert "losing one on T2" in few.text and "(two:" in few.text
    quarter = result(me, denial_sides["basics"], "Ghost Quarter", "denial")
    assert "they fetch a basic back" in quarter.text
    assert value(quarter) <= value(basics) + 0.01
    assert "no basic to fetch back" in result(me, denial_sides["few"], "Ghost Quarter", "denial").text
    # Denial on T2 delays their plan by the early turns too, and more against few nonbasic lands.
    early_few, early_basics = few.as_dict()["dropEarly"], basics.as_dict()["dropEarly"]
    assert len(early_few) == len(EARLY_TURNS) and max(early_few) > max(early_basics)
    assert f"their plan by T{EARLY_TURNS[-1]}" in few.text


LANDS = {"Dark Depths": 4, "Thespian's Stage": 4, "Breeding Pool": 4}
SMALL = {"Dragon's Rage Channeler": 4, "Heartfire Hero": 4, "Cacophony Scamp": 4, "Monk": 4, "Lotus Petal": 4}


@pytest.fixture(scope="module")
def tax_sides() -> dict[str, Side]:
    me = side("me", {"Maze of Ith": 4}, "Forest", True)
    return {"me": me, "big": side("opponent", LANDS, "Forest", False),
            "small": side("opponent", SMALL, "Mountain", False)}


def test_an_attack_tax_neutralises_few_big_threats_more_than_many_small_ones(tax_sides: dict[str, Side]) -> None:
    me, big, small = tax_sides["me"], tax_sides["big"], tax_sides["small"]
    vs_big = result(me, big, "Maze of Ith", "tax")
    vs_small = result(me, small, "Maze of Ith", "tax")
    share_big = value(vs_big) / big.odds.base[-1]
    share_small = value(vs_small) / small.odds.base[-1] if small.odds.base[-1] else 0.0
    assert share_big > 0.3 and share_big > share_small
    assert "neutralises their biggest attacker" in vs_big.text
    assert "neutralises Marit Lage" in vs_big.text and "without killing it" in vs_big.text
    assert vs_big.as_dict()["dropEarly"] is None  # a tax slows their damage, not their plan


SNT = {"Show and Tell": 4, "Griselbrand": 4, "Lotus Petal": 4}


@pytest.fixture(scope="module")
def counter_sides() -> dict[str, Side]:
    me = side("me", {"Force of Will": 4, "Brainstorm": 8}, "Island", True)
    return {"me": me, "stack": side("opponent", SNT, "Island", False),
            "lands": side("opponent", LANDS, "Forest", False)}


def test_a_counter_stops_a_stack_combo_but_not_a_land_combo(counter_sides: dict[str, Side]) -> None:
    me = counter_sides["me"]
    stack = result(me, counter_sides["stack"], "Force of Will", "counter")
    lands = result(me, counter_sides["lands"], "Force of Will", "counter")
    assert value(stack) > 0.05 and value(lands) < 0.01
    assert "Show and Tell" in stack.text
    assert "can't stop Thespian's Stage → Dark Depths" in lands.text and "don't use the stack" in lands.text
    assert "Griselbrand" not in stack.pieces.get(0, [])  # put onto the battlefield, never cast
    # Countering Show and Tell in time keeps their plan offline by the early turns; the land combo never.
    assert max(stack.as_dict()["dropEarly"]) > 0.05 and max(lands.as_dict()["dropEarly"]) < 0.01
    assert f"their plan by T{EARLY_TURNS[-1]}" in stack.text


# -- timing and exchanges -------------------------------------------------------------------------------------


DREAD = {"Phyrexian Dreadnought": 4, "Torpor Orb": 4, "Lotus Petal": 4, "Ancient Tomb": 4}


def test_a_late_answer_is_worth_about_nothing_against_a_fast_line() -> None:
    me = side("me", {"Otawara, Soaring City": 4}, "Island", True)
    them = side("opponent", DREAD, "Mountain", False)
    from deepdeck_examples.effect_graph.matchup_report import find_cuts

    cuts, _, _ = find_cuts(me, them)
    mine = [c for c in cuts if c.card == "Otawara, Soaring City"]
    assert mine
    answer = answering(me, them)["Otawara, Soaring City"]
    anytime = timed_removed(them, mine, None)
    in_time = timed_removed(them, mine, answer.ready)
    assert anytime > 0.1 and in_time < anytime / 3
    instant = Use("Free", ZERO, 1.0, ())
    assert timed_removed(them, mine, [1.0] * 6) == anytime and instant.mana_total == 0
    from deepdeck_examples.effect_graph import analyze_effect_graph
    from deepdeck_examples.effect_graph.matchup_report import matchup_report

    graph = build_effect_graph(counted({"Otawara, Soaring City": 4}, "Island"), counted(DREAD, "Mountain"))
    report = matchup_report({"me": me, "opponent": them}, analyze_effect_graph(graph, samples=200))
    row = next(r for r in report["cards"]["me"] if r["card"] == "Otawara, Soaring City")
    # Dreadnought needs two hits: a 4-mana bounce on the way is in time against the lethal turn.
    assert "bounces Phyrexian Dreadnought" in row["reason"] and row["tone"] != "bad"
    assert 0 < row["cutValue"] <= anytime and row["exchange"]["mana"] < 0


def test_an_exchange_counts_what_the_line_spent_minus_what_it_banked() -> None:
    swords = use_of(CARDS["Swords to Plowshares"], profile("Swords to Plowshares"))
    assert swords is not None and swords.mana_total == 1 and swords.cards == 1
    them = side("opponent", {"Show and Tell": 4, "Griselbrand": 2, "Atraxa, Grand Unifier": 2, "Lotus Petal": 4},
                "Island", False)
    index = next(i for i, line in enumerate(them.lines) if "Griselbrand" in line.goal)
    cards, mana = invested(them, index, "Griselbrand", "exile")
    assert cards == 2 and mana == 3  # Show and Tell is spent with it
    trade = exchange(swords, them, index, "Griselbrand", "exile")
    assert trade.cards == 1 and trade.mana == 2 and trade.text().startswith("+1 card, +2 mana vs")
    atraxa = next(i for i, line in enumerate(them.lines) if "Atraxa, Grand Unifier" in line.goal)
    worse = exchange(swords, them, atraxa, "Atraxa, Grand Unifier", "exile")
    assert worse.cards < trade.cards - 2 and worse.factor() < trade.factor()
    countered, _ = invested(them, index, "Show and Tell", "counter")
    assert countered == 1


# -- pitch costs ---------------------------------------------------------------------------------------------


def copies(**counts: int) -> dict[str, dict[str, Any]]:
    return {n.replace("_", " "): {**CARDS[n.replace("_", " ")], "copies": k} for n, k in counts.items()}


def test_the_pitch_needs_another_matching_card_than_the_copy_cast() -> None:
    blue = {"kind": "colorContains", "value": "Blue"}
    deck = copies(Force_of_Will=4, Brainstorm=8, Lightning_Bolt=20, Island=28)
    assert pitch_fodder(deck, "Force of Will", blue) == 11  # the other three Forces count, not the one cast
    lone = copies(Force_of_Will=1, Lightning_Bolt=31, Island=28)
    assert pitch_fodder(lone, "Force of Will", blue) == 0
    assert pitch_odds(0, 60, 3, True) == 0.0
    # A couple of other blue cards rarely meet it; most of the deck blue almost always does.
    few, many = pitch_odds(3, 60, 2, True), pitch_odds(23, 60, 2, True)
    assert few < 0.35 and many > 0.9
    # The hand of turn T: seen cards but the Force, minus one spent a turn from T2.
    assert pitch_odds(11, 60, 1, True) == pitch_odds(11, 60, 3, True)  # 6 others on the play
    assert pitch_odds(11, 60, 0, False) < pitch_odds(11, 60, 1, False)  # their T1 on the draw: 6 others, then 7


@pytest.fixture(scope="module")
def pitch_sides() -> dict[str, Side]:
    return {"many": side("me", {"Force of Will": 4, "Brainstorm": 20}, "Island", True),
            "few": side("me", {"Force of Will": 4, "Lightning Bolt": 20}, "Island", True),
            "draw": side("me", {"Force of Will": 4, "Brainstorm": 20}, "Island", False),
            "them": side("opponent", SNT, "Island", False)}


def test_a_pitch_counter_needs_a_deck_of_its_colour(pitch_sides: dict[str, Side]) -> None:
    many, few, them = pitch_sides["many"], pitch_sides["few"], pitch_sides["them"]
    ready_many = answering(many, them)["Force of Will"].ready
    ready_few = answering(few, them)["Force of Will"].ready
    assert ready_many[0] > 0.35 and ready_few[0] < 0.15  # T1: no mana, the pitch is the only way
    assert all(f <= m for f, m in zip(ready_few, ready_many, strict=True))
    assert value(result(few, them, "Force of Will", "counter")) < value(result(many, them, "Force of Will", "counter"))
    use = answering(many, them)["Force of Will"].use
    assert pitch_note(many, use, 2) == "Force of Will: 23 other blue cards, pitch available 96% of the time by T2"
    # On the draw it is castable on their turn 1, before my first draw.
    assert answering(pitch_sides["draw"], them)["Force of Will"].ready[0] > 0.35
