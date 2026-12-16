"""Deck profiles from composition alone (`deepdeck_examples.deck_profile`).

The odds are exact, so they are checked against closed-form hypergeometric sums; the card
readings are checked on the Engine IR of real cards (`tests/fixtures/card_ir.json`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from deepdeck_examples.deck_profile import (
    LandKind,
    ManaBase,
    cards_seen,
    cheapest_cost,
    land_kind,
    mana_role,
    profile_deck,
)

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def card(name):
    return {"name": name, **{k: v for k, v in IR[name].items() if v is not None}}


def filler(n, cost="{1}{U}"):
    return [{"name": f"Spell {i}", "typeLine": "Instant", "manaCost": cost, "rules": []} for i in range(n)]


def at_least(total, matching, seen, k):
    """Closed form: P(at least k matching among seen)."""
    return sum(math.comb(matching, j) * math.comb(total - matching, seen - j) for j in range(k, seen + 1)) / math.comb(total, seen)


BASIC = LandKind(1, True, False)


def test_basic_lands_recover_the_hypergeometric_odds():
    # 24 basics in 60: P(3 lands by turn 3 on the play) is P(at least 3 lands in 9 cards).
    base = ManaBase(((BASIC, 24),), 60)
    assert base.p_mana(3, 3) == pytest.approx(at_least(60, 24, 9, 3))
    assert base.p_mana(3, 3, on_play=False) == pytest.approx(at_least(60, 24, 10, 3))
    assert cards_seen(3) == 9 and cards_seen(3, on_play=False) == 10
    # Classic: 17 lands in 40, at least 2 in the opening seven.
    assert ManaBase(((BASIC, 17),), 40).p_lands(2, 7, 7) == pytest.approx(at_least(40, 17, 7, 2))


def test_two_mana_lands_and_disruption():
    tomb, waste = LandKind(2, False, False), LandKind(1, False, False)
    base = ManaBase(((tomb, 8), (BASIC, 12)), 60)
    # Mana on turn 2 with one Ancient Tomb and one basic seen: 3.
    assert base.mana((1, 1), 2) == 3
    # Wasteland hits the Tomb, Port taps it; a basic-only start is safe from Wasteland.
    assert base.mana((1, 1), 2, "wasteland") == 1
    assert base.mana((1, 1), 2, "port") == 1
    assert base.mana((0, 2), 2, "wasteland") == 2
    # Daze asks for one more mana: with basics only it is P(K + 1 lands) by the same turn.
    basics = ManaBase(((BASIC, 20),), 60)
    assert basics.p_mana(2, 3, scenario="daze") == pytest.approx(at_least(60, 20, 9, 3))
    # Stifle on a fetch only matters when a fetch was played.
    fetch = LandKind(1, True, True)
    fetches = ManaBase(((fetch, 8), (waste, 10)), 60)
    assert fetches.mana((1, 1), 2, "stifle") == 1
    assert fetches.mana((0, 2), 2, "stifle") == 2


def test_land_kinds_from_the_ir():
    basics = {"Island", "Swamp"}
    assert land_kind(card("Island"), basics) == LandKind(1, True, False)
    assert land_kind(card("Polluted Delta"), basics) == LandKind(1, True, True)
    assert land_kind(card("Polluted Delta"), set()) == LandKind(1, False, True)
    assert land_kind(card("Ancient Tomb"), basics) == LandKind(2, False, False)
    assert land_kind(card("Wasteland"), basics) == LandKind(1, False, False)
    assert land_kind(card("Eye of Ugin"), basics).value == 0


def test_cheapest_costs_and_mana_roles():
    assert cheapest_cost(card("Force of Will")) == 0  # pitch
    assert cheapest_cost(card("Daze")) == 0  # return an Island
    assert cheapest_cost(card("Murktide Regent")) == 2  # delve pays the generic part
    assert cheapest_cost(card("Simian Spirit Guide")) == 0  # exiled from hand
    assert cheapest_cost(card("Reanimate")) == 1
    assert mana_role(card("Lotus Petal")) == "oneShot"
    assert mana_role(card("Dark Ritual")) == "ritual"


def test_profile_reads_the_ways_to_win():
    deck = (
        [card("Swamp")] * 10 + [card("Polluted Delta")] * 4 + [card("Reanimate")] * 4 + [card("Goryo's Vengeance")] * 4
        + [card("Griselbrand")] * 4 + [card("Dark Ritual")] * 4 + filler(30, "{B}")
    )
    p = profile_deck("Test Reanimator", deck)
    assert p.lands == 14 and p.fetches == 4 and p.wasteland_safe == 14
    assert p.key_mana == 2  # Goryo's Vengeance; Griselbrand is cheated in, not cast
    assert p.cheated == 4
    assert p.win_paths["cheat"] == {"enablers": 8, "targets": 4}
    assert p.win_paths["combat"]["creatures"] == 0  # Griselbrand is not a creature it casts
    assert p.graveyard_cards == 8
    assert p.disruption["wasteland"] == pytest.approx(p.one_late)  # only safe lands
    assert "reanimating 4 big creatures with 8 spells" in p.sentence
    assert "4 one-shot mana spells not counted" in p.sentence
