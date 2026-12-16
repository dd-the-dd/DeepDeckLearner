"""Card scores weighted by regime (`deepdeck_examples.regime_scores`)."""

from __future__ import annotations

import pytest

from deepdeck_examples.regime_scores import (
    CARD_POINTS,
    TURN_POINTS,
    card_scores,
    effects,
    rank_changes,
)

THREAT = {"card": "Threat", "dropEarly": [0.10, 0.20, 0.15], "turnShift": 2.0, "cutValue": 0.0}
COUNTER = {"card": "Counter", "dropEarly": [0.0, 0.0, 0.0], "cutValue": 0.25, "cutEarly": [0.30, 0.40, 0.35],
           "exchange": {"cards": -1.0}}
DRAW = {"card": "Two for one", "cutValue": 0.05, "exchange": {"cards": 1.0}}


def test_effects_per_regime():
    threat = effects(THREAT, combo_side=False, facing_combo=False)
    assert threat["race"] == pytest.approx(0.20 + 2.0 * TURN_POINTS)
    assert threat["comboImminent"] == 0.0 and threat["attrition"] == 0.0
    counter = effects(COUNTER, combo_side=False, facing_combo=True)
    assert counter["comboImminent"] == pytest.approx(0.40)  # their plan by turn 3
    assert counter["attrition"] == pytest.approx(0.25)  # a card lost is not counted against it
    assert effects(DRAW, combo_side=False, facing_combo=False)["attrition"] == pytest.approx(0.05 + CARD_POINTS)
    # The combo side's own pieces carry its early plan.
    assert effects(THREAT, combo_side=True, facing_combo=False)["comboImminent"] == pytest.approx(0.20)


def test_regimes_reorder_the_cards():
    race = card_scores([THREAT, COUNTER, DRAW], {"race": 1.0}, combo_side=False, facing_combo=True)
    combo = card_scores([THREAT, COUNTER, DRAW], {"comboImminent": 1.0}, combo_side=False, facing_combo=True)
    assert race[0].card == "Threat" and combo[0].card == "Counter"
    mixed = card_scores([THREAT, COUNTER], {"comboImminent": 0.5, "race": 0.3, "attrition": 0.2},
                        combo_side=False, facing_combo=True)
    counter = next(s for s in mixed if s.card == "Counter")
    assert counter.total == pytest.approx(0.5 * 0.40 + 0.3 * 0.25 + 0.2 * 0.25)
    assert counter.explain().startswith("Counter: 32.5 pts = combo 50% × 40.0")
    assert rank_changes(combo)[0][0] in {"Threat", "Counter"}
