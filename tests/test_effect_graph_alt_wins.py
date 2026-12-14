"""Alternate wins read from the IR: Thassa's Oracle (library <= devotion) with Doomsday (leaves five)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.factors import card_factors, library_setter, net_draws
from deepdeck_examples.effect_graph.lethal import threat_of
from deepdeck_examples.effect_graph.lines import line_label, run_lines

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def test_oracle_wins_with_a_library_no_larger_than_its_own_devotion() -> None:
    goals = [f.goal for f in card_factors(CARDS["Thassa's Oracle"]) if f.goal]
    assert goals == [{"stat": '{"of": "cards", "owner": "me", "stat": "count", "where": null, "zone": "library"}',
                      "value": 2, "operator": "<=", "axis": "win"}]


def test_doomsday_leaves_five_and_cantrips_net_one_card() -> None:
    assert library_setter(CARDS["Doomsday"]) == 5
    assert library_setter(CARDS["Brainstorm"]) is None
    assert [net_draws(CARDS[n]) for n in ("Brainstorm", "Ponder", "Doomsday")] == [1, 1, 0]


def test_doomsday_deck_has_an_oracle_line_that_wins_when_online() -> None:
    counts = {"Doomsday": 4, "Thassa's Oracle": 2, "Brainstorm": 4, "Ponder": 4, "Dark Ritual": 4,
              "Underground Sea": 20}
    cards = [CARDS[n] for n, k in counts.items() for _ in range(k)] + [CARDS["Island"]] * 22
    graph = build_effect_graph(cards)
    search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), samples=200, definitions=cards)
    wins = [line for line in lines if line.family == "altWin"]
    assert wins and wins[0].impact == 1.0
    line = wins[0]
    assert line.goal == ("Thassa's Oracle", "Doomsday")
    assert line_label(line) in {"Doomsday → Brainstorm → Thassa's Oracle (wins the game)",
                                "Doomsday → Ponder → Thassa's Oracle (wins the game)"}
    assert line.curve[-1] > 0.3
    threat = threat_of(search, line)
    assert threat.kind == "kill" and threat.offset(targets=search.win) == 0
