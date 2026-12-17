"""Spell loops read from the Rule IR (`effect_graph.spell_loops`) and their lines.

Cards come from the Engine IR fixture `tests/fixtures/spell_loop_ir.json` (Izzet Zaffai): Zaffai and the
Tempests lets its controller cast an instant or sorcery from hand free once each turn; Ghostly Flicker
flickers Zaffai and Archaeomancer, whose enter trigger returns Ghostly Flicker to hand, and the new Zaffai
may cast it free again.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.lethal import threat_of
from deepdeck_examples.effect_graph.lines import run_lines
from deepdeck_examples.effect_graph.loops import BATTLEFIELD, Piece, find_loops
from deepdeck_examples.effect_graph.win import Push

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "spell_loop_ir.json").read_text(encoding="utf-8"))["cards"]
ZAFFAI, ARCHAEOMANCER, FLICKER = "Zaffai and the Tempests", "Archaeomancer", "Ghostly Flicker"


def loops_of(*names: str) -> list[Any]:
    return find_loops({n: CARDS[n] for n in names}, dict.fromkeys(names, 1))


def test_flicker_archaeomancer_and_zaffai_cast_unbounded_spells() -> None:
    [loop] = loops_of(ZAFFAI, ARCHAEOMANCER, FLICKER, "Empty the Warrens", "Guttersnipe")
    assert set(loop.pieces) == {Piece(ZAFFAI, BATTLEFIELD), Piece(ARCHAEOMANCER, BATTLEFIELD), Piece(FLICKER, "hand")}
    assert loop.casts == 1 and loop.gain == Push()
    assert loop.actions == (f"cast {FLICKER} free ({ZAFFAI}): flicker {ARCHAEOMANCER} and {ZAFFAI}, "
                            f"return {FLICKER} to hand",)
    # Empty the Warrens is a sorcery Zaffai casts free; Guttersnipe is a creature to cast.
    assert set(loop.finishers) == {("Empty the Warrens", True), ("Guttersnipe", False)}
    assert "It wins with a finisher" in loop.notes()[1]


def test_without_a_free_cast_the_flicker_costs_mana_and_is_no_loop() -> None:
    assert loops_of(ARCHAEOMANCER, FLICKER, "Empty the Warrens") == []


def test_a_conditional_enter_trigger_is_not_a_free_regrowth() -> None:
    # Tenacious Tomeseeker returns a spell only "if it was bargained": not when it is flickered.
    assert loops_of(ZAFFAI, "Tenacious Tomeseeker", FLICKER) == []


def test_the_loop_line_needs_a_finisher_and_kills_when_online() -> None:
    counts = {ZAFFAI: 1, ARCHAEOMANCER: 1, FLICKER: 1, "Empty the Warrens": 1, "Island": 20, "Mountain": 17}
    cards = [CARDS[n] for n, k in counts.items() for _ in range(k)]
    graph = build_effect_graph(cards)
    search, lines, pruned = run_lines(graph, chains=chains(GraphIndex(graph)), samples=200, definitions=cards)
    loop = next(line for line in lines + pruned if line.family == "loop")
    roles = {(g.role, g.label) for g in loop.groups}
    assert ("inHand", FLICKER) in roles and ("loopFinisher", "finisher") in roles
    assert threat_of(search, loop).kind == "kill"
