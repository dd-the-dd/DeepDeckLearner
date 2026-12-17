"""The matchup sheet's arithmetic (`deepdeck_examples.matchup_sheet`)."""

from __future__ import annotations

import math

import pytest

from deepdeck_examples.matchup_sheet import (
    at_least_one,
    engine_record,
    key_cards,
    kill_law,
    path_kind,
    race,
    wilson,
)


def test_kill_law_is_the_difference_of_the_curve():
    assert kill_law([0.0, 0.25, 0.5, 0.5]) == [0.0, 0.25, 0.25, 0.0]
    assert kill_law([0.3, 0.2]) == [0.3, 0.0]  # a sampled curve never goes down


def test_race_gives_equal_turns_to_the_side_on_the_play():
    sure_turn_two = [0.0, 1.0, 1.0]
    on_play = race(sure_turn_two, sure_turn_two, on_play=True)
    on_draw = race(sure_turn_two, sure_turn_two, on_play=False)
    assert (on_play.win, on_play.lose, on_play.late) == (1.0, 0.0, 0.0)
    assert (on_draw.win, on_draw.lose) == (0.0, 1.0)


def test_race_adds_up_and_counts_the_late_game_as_a_coin_flip():
    mine, theirs = [0.1, 0.3, 0.5, 0.6], [0.0, 0.2, 0.4, 0.45]
    for on_play in (True, False):
        r = race(mine, theirs, on_play=on_play)
        assert r.win + r.lose + r.late == pytest.approx(1.0)
        assert r.late == pytest.approx(0.4 * 0.55)
        assert r.score == pytest.approx(r.win + r.late / 2)
    assert race(mine, theirs, on_play=True).win > race(mine, theirs, on_play=False).win
    nobody = race([0.0, 0.0], [0.0, 0.0], on_play=True)
    assert nobody.score == 0.5


def test_wilson_interval():
    low, high = wilson(0.5, 25)
    assert low == pytest.approx(0.3175, abs=1e-3) and high == pytest.approx(0.6825, abs=1e-3)
    assert wilson(0.0, 0) == (0.0, 1.0)


def test_engine_record_counts_draws_as_half_and_splits_seats():
    rows = [{"result": 1.0, "subjectStarts": True}, {"result": 0.5, "subjectStarts": False},
            {"result": 0.0, "subjectStarts": False}]
    record = engine_record(rows, "reference r1")
    assert record is not None
    assert record.games == 3 and record.score == pytest.approx(0.5)
    assert record.play == (1, 1.0) and record.draw == (2, 0.25)


def test_paths_and_key_cards():
    assert path_kind([{"cards": ["Reanimate", "Griselbrand"], "kind": "clock"}], {"Reanimate"}) == "combo"
    assert path_kind([{"cards": ["Death's Shadow"], "kind": "clock"}], {"Reanimate"}) == "combat"
    assert path_kind([], set()) == "none"
    rows = [{"card": "A", "tone": "good", "dropEarly": [0.1, 0.2], "reason": "a"},
            {"card": "B", "tone": "bad", "cutValue": 0.9},
            {"card": "C", "tone": "good", "cutValue": 0.3, "reason": "c"}]
    assert [c["card"] for c in key_cards(rows)] == ["C", "A"]
    assert at_least_one(4, 60, 8) == pytest.approx(1 - math.comb(56, 8) / math.comb(60, 8))
    assert at_least_one(0, 60, 8) == 0.0
