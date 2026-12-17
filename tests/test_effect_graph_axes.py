"""Synergy axes read from the effect graph (`effect_graph.axes`), on the real IR of two gold lists.

Gold cases are tests only: the reader names no card.
"""

from __future__ import annotations

import json
from pathlib import Path

from deepdeck_examples.effect_graph.axes import (
    board_width_axis,
    deck_cards,
    read_axes,
    spell_count_axis,
)

DECKS = json.loads((Path(__file__).parent / "fixtures" / "synergy_ir.json").read_text(encoding="utf-8"))["decks"]


def split(name):
    cards = DECKS[name]
    return ([c for c in cards if not c.get("isSideboard")], [c for c in cards if c.get("isSideboard")])


def test_ruby_storm_is_a_spell_count_deck_with_storm_payoffs():
    main, side = split("rubyStorm")
    axis = spell_count_axis(deck_cards(main), sideboard=deck_cards(side))
    assert axis is not None
    assert {"Grapeshot", "Empty the Warrens"} <= {p.name for p in axis.payoffs}
    roles = {c.name: c.role for c in axis.cards}
    assert roles["Seething Song"] == roles["Desperate Ritual"] == "mana"  # rituals pay for themselves
    assert roles["Reckless Impulse"] == "access" and roles["Ruby Medallion"] == "reducer"
    top = [c for c in axis.cards[:10] if c.copies == 4]
    assert len(top) >= 9  # the model's best feeders are the list's 4-ofs
    assert board_width_axis(deck_cards(main)) is None


def test_naya_energy_goes_wide_and_clears_blockers():
    main, _ = split("nayaEnergy")
    cards = deck_cards(main)
    baseline = {1: 1.137, 2: 1.324, 3: 1.259}  # the 143-list corpus baseline (bodies over three turns)
    axis = board_width_axis(cards, baseline=baseline)
    assert axis is not None
    above = {c.name: c.above_curve for c in axis.cards}
    assert above["Ocelot Pride"] > 1 and above["Ajani, Nacatl Pariah // Ajani, Nacatl Avenger"] > 1
    assert "Goblin Bombardment" in {p.name for p in axis.payoffs}
    assert "Swords to Plowshares" in {e.name for e in axis.enablers}
    assert spell_count_axis(cards) is None


def test_a_deck_of_lands_and_removal_has_no_axis():
    main, _ = split("nayaEnergy")
    lands_and_removal = [c for c in main if "Land" in str(c.get("typeLine")) or c["name"] == "Swords to Plowshares"]
    assert read_axes(lands_and_removal) == []
