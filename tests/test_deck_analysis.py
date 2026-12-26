"""A deck's whole analysis: combos that share pieces are one line, with odds, and hate against them is found."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from deepdeck_examples.deck_insights.analysis import analyse, combo_plans, drawn, merged
from deepdeck_examples.deck_insights.combos import combos, readable

_READ = json.loads((Path(__file__).parent / "fixtures" / "combo_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = _READ.get("cards", _READ)
ISLAND = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": [], "oracleText": ""}


def deck(**_: Any) -> list[dict[str, Any]]:
    names = {"Cephalid Illusionist": 4, "Nomads en-Kor": 4, "Shuko": 2}
    return [CARDS[n] for n, k in names.items() for _ in range(k)] + [ISLAND] * 50


def test_combos_that_differ_by_one_card_are_one_line() -> None:
    [line] = merged(combos(deck())["items"])
    assert sorted(sorted(slot) for slot in line["slots"]) == [["Cephalid Illusionist"], ["Nomads en-Kor", "Shuko"]]
    [plan] = combo_plans([line], CARDS)
    assert {tuple(p["cards"]) for p in plan["pieces"]} >= {("Cephalid Illusionist",), ("Nomads en-Kor", "Shuko")}


def test_drawn_odds_count_every_copy_that_fills_a_slot() -> None:
    copies = {"A": 4, "B": 3, "C": 1}
    both = drawn([{"A"}, {"B", "C"}], {}, copies, 60)
    assert both == sorted(both) and both == drawn([{"A"}, {"B"}], {}, {"A": 4, "B": 4}, 60)
    without = [math.comb(60 - n, 7) / math.comb(60, 7) for n in (4, 4, 8)]
    assert abs(both[0] - (1 - without[0] - without[1] + without[2])) < 0.0001


def test_the_analysis_says_what_it_read_of_the_deck_only() -> None:
    odd = {"name": "Unread", "typeLine": "Artifact", "manaCost": "{1}", "oracleText": "One.\nTwo.", "rules": []}
    found = analyse(deck(), [odd])
    assert found["lines"][0]["source"] == "combo" and found["lines"][0]["level"] == "proven"
    assert found["unread"] == []
    marker = {**ISLAND, "name": "Companion", "isGamePiece": True}
    assert analyse([*deck(), marker, marker])["lines"][0]["odds"] == found["lines"][0]["odds"]


def test_a_card_printed_on_both_sides_is_read_once() -> None:
    rule = {"kind": "activatedAbility"}
    card = {"name": "Forest // Forest", "typeLine": "Basic Land — Forest", "oracleText": "({T}: Add {G}.)\nTap it.\nTap it.", "rules": [rule]}
    assert readable(card)
