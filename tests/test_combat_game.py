"""The combat game behind the regimes: exchanges, best blocks, clocks and the counterattack."""

from __future__ import annotations

import math

import pytest

from deepdeck_examples.combat_game import (
    NEVER,
    Body,
    best_blocks,
    combat_clock,
    coupled_race,
    exchange,
    forced_defense,
    p_answer,
)


def body(name, power, toughness, *keywords):
    return Body(name, power, toughness, frozenset(keywords))


BEAR, OGRE = body("Bear", 2, 2), body("Ogre", 3, 3)


def test_exchanges_follow_first_strike_deathtouch_and_indestructible():
    assert exchange(body("Knight", 2, 2, "firststrike"), BEAR) == (False, True)
    assert exchange(body("Snake", 1, 1, "deathtouch"), body("Giant", 5, 5)) == (True, True)
    assert exchange(OGRE, body("Golem", 2, 2, "indestructible")) == (False, False)


def test_trample_and_chump_blocks_only_at_lethal():
    assert best_blocks([body("Wurm", 5, 5, "trample")], [BEAR], 20).through == 5
    assert best_blocks([body("Wurm", 5, 5, "trample")], [BEAR], 5).through == 3
    assert best_blocks([body("Giant", 5, 5)], [BEAR], 20).through == 5
    assert best_blocks([body("Giant", 5, 5)], [BEAR], 5).through == 0


def test_clock_spends_trades():
    # Two bears into one bear: one trade, then 2 a turn for the 20 life.
    clock = combat_clock([BEAR, BEAR], [BEAR], 20)
    assert (clock.damage, clock.turns) == (2, 10)
    assert combat_clock([OGRE], [OGRE], 20).turns == NEVER
    assert combat_clock([BEAR] * 4, [OGRE] * 3, 20).turns == NEVER, "no attack that loses material"


def test_forced_defense_and_vigilance():
    assert forced_defense([OGRE] * 3, [BEAR] * 4, 4, 20) is not None
    assert forced_defense([OGRE] * 3, [BEAR] * 4, 20, 20) is None
    # A vigilant attacker stays home as a blocker: no forced defense.
    assert forced_defense([OGRE], [BEAR], 2, 20) is not None
    assert forced_defense([body("Ogre", 3, 3, "vigilance")], [BEAR], 2, 20) is None


def test_coupled_race_holds_back_and_counts_initiative():
    race = coupled_race([OGRE] * 3, [BEAR] * 4, 4, 20, we_start=True)
    assert race.held_back
    flier = body("Bird", 2, 2, "flying")
    assert coupled_race([flier], [body("Bat", 2, 2, "cantbeblocked")], 4, 4, we_start=True).winner == "us"
    assert coupled_race([flier], [body("Bat", 2, 2, "cantbeblocked")], 4, 4, we_start=False).winner == "them"


def test_p_answer_matches_the_hypergeometric():
    # Classic: at least one of 4 copies in a 7-card opening hand from 60 cards.
    assert p_answer(60, 4, 7) == pytest.approx(1 - math.comb(56, 7) / math.comb(60, 7))
    assert p_answer(60, 4, 7) == pytest.approx(0.3995, abs=1e-4)
    assert p_answer(40, 0, 10) == 0.0
