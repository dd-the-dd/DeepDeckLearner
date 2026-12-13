"""Land engines applied to every line: extra drops, lands put from hand, digs and a rebuy, from the IR."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.land_play import LandEngine
from deepdeck_examples.effect_graph.line_odds import first_possible
from deepdeck_examples.effect_graph.lines import LineSearch, analyze_lines, run_lines

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]


def deck(counts: dict[str, int], filler: str = "Swords to Plowshares") -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (60 - len(cards))


def order(search: LineSearch, hand: list[str], top: list[str], rest: str = "Swords to Plowshares") -> list[str]:
    """`hand` (seven cards), then `top` in that order, then the rest of the library."""
    library = [n for n, k in search.deck.copies.items() for _ in range(k)]
    for card in hand + top:
        library.remove(card)
    library.sort(key=lambda n: (n != rest, n))
    return hand + top + library


def engine_for(counts: dict[str, int], filler: str = "Swords to Plowshares", *, on_the_play: bool = True
               ) -> tuple[LineSearch, LandEngine]:
    search = LineSearch(build_effect_graph(deck(counts, filler)), horizon=6, on_the_play=on_the_play)
    return search, search.land_engine()


def test_manabond_puts_depths_and_stage_in_on_turn_one_for_a_turn_two_marit_lage() -> None:
    counts = {"Dark Depths": 4, "Thespian's Stage": 4, "Manabond": 4, "Forest": 16}
    graph = build_effect_graph(deck(counts))
    search, lines, pruned = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=4, samples=200)
    engine = search.land_engine()
    assert engine.active and engine.cards == ["Manabond"]
    copy = next(line for line in lines + pruned if line.family == "copy")
    hand = ["Forest", "Manabond", "Dark Depths", "Thespian's Stage", "Swords to Plowshares", "Swords to Plowshares", "Swords to Plowshares"]
    shuffled = order(search, hand, ["Forest", "Forest"])
    trace = engine.trace(shuffled)
    # Turn 1: Forest, Manabond; end step: Dark Depths and Thespian's Stage onto the battlefield.
    assert trace.lands[0] == 3 and trace.caps[1] == 4
    assert trace.marit == 2
    assert engine.first(copy.model, trace, 6, copy.goal) == 2
    # One land a turn: Depths and Stage, then two more lands for {2} and the Stage: turn 4.
    assert first_possible(copy.model, shuffled, 6, True) == 4
    assert engine.combined(copy.model, shuffled, 6, copy.goal) == 2
    # The line's curve is the engine's (labelled), its one-land-a-turn curve kept.
    assert copy.method == "monteCarlo" and copy.exact is not None
    assert copy.curve[1] > copy.exact[1] == 0.0
    report = analyze_lines(found=(search, lines, pruned))
    row = next(r for r in report["lines"] + report["pruned"] if r["goal"] == ["Dark Depths"])
    assert row["exactCurve"][1] == 0.0 and any("land engines" in n for n in row["notes"])
    if "lethal" in row:  # a kill: made on turn T, lethal on turn T + 1
        assert row["lethal"]["kind"] == "kill" and row["lethal"]["method"] == "monteCarlo"
        assert row["lethal"]["curve"][2] >= copy.curve[1]


def test_exploration_plays_four_lands_by_turn_two() -> None:
    search, engine = engine_for({"Exploration": 4, "Forest": 30})
    hand = ["Forest", "Exploration", "Forest", "Forest", "Forest", "Swords to Plowshares", "Swords to Plowshares"]
    trace = engine.trace(order(search, hand, ["Forest"]))
    assert trace.lands[:2] == [2, 4]
    assert trace.caps[:2] == [1, 4]  # turn 2: two lands in play, two drops
    report = analyze_lines(found=run_lines(search.graph, horizon=4, samples=300))
    metrics = {m["id"]: m["p"] for m in report["explosive"]["metrics"]}
    assert 0 < metrics["lands4T2"] < 1


def test_treasure_hunt_then_manabond_dumps_every_land_found() -> None:
    search, engine = engine_for({"Treasure Hunt": 4, "Manabond": 4, "Field of the Dead": 4, "Breeding Pool": 8,
                                 "Forest": 8, "Island": 8, "Hedge Maze": 4, "Wasteland": 4})
    hand = ["Forest", "Manabond", "Island", "Treasure Hunt", "Swords to Plowshares", "Swords to Plowshares", "Swords to Plowshares"]
    found = ["Wasteland", "Hedge Maze", "Field of the Dead", "Breeding Pool"]
    shuffled = order(search, hand, ["Island", *found, "Swords to Plowshares"])
    trace = engine.trace(shuffled)
    # Turn 1: Forest, Manabond (one land in hand: kept). Turn 2: draw Island, play one, Treasure Hunt reveals
    # four lands and a spell;
    # the end step puts all of them onto the battlefield.
    assert trace.lands[0] == 1 and trace.lands[1] == 7  # the second Island waited in hand
    for card in found:
        assert trace.after[1][card] >= 1
    assert trace.visible[1]["Wasteland"] == 0 and trace.visible[2]["Wasteland"] == 1
    assert trace.names[1] == 6


def test_mystic_sanctuary_puts_the_dig_back_on_top_only_when_it_enters_untapped() -> None:
    graph = build_effect_graph(deck({"Treasure Hunt": 4, "Mystic Sanctuary": 4, "Island": 20}))
    sanctuary = next(c for c in graph["cards"] if c["name"] == "Mystic Sanctuary")
    assert sanctuary["profile"]["mana"]["untappedWith"]["atLeast"] == 3
    assert any(n.get("entersUntapped") for n in graph["nodes"] if n.get("card") == "Mystic Sanctuary")
    search = LineSearch(graph, horizon=6)
    engine = search.land_engine()
    assert engine.play_out.used_cards()["rebuy"] == ["Mystic Sanctuary"]
    hand = ["Island", "Island", "Island", "Mystic Sanctuary", "Treasure Hunt", "Swords to Plowshares", "Swords to Plowshares"]
    shuffled = order(search, hand, ["Swords to Plowshares"] * 5)
    trace = engine.play_out.play(shuffled, 6, True)
    # T2 Treasure Hunt; T3 the third Island; T4 the Sanctuary enters untapped and puts the Hunt on top;
    # T5 draws the Hunt again instead of a new card.
    assert trace.rebuys == 1
    assert sum(trace.visible[4].values()) == sum(trace.visible[3].values())
    two_islands = ["Island", "Island", "Mystic Sanctuary", "Treasure Hunt", "Swords to Plowshares", "Swords to Plowshares", "Swords to Plowshares"]
    assert engine.play_out.play(order(search, two_islands, ["Swords to Plowshares"] * 5), 6, True).rebuys == 0


def test_a_deck_without_land_engines_keeps_its_exact_lines() -> None:
    graph = build_effect_graph(deck({"Griselbrand": 4, "Reanimate": 4, "Entomb": 4, "Swamp": 20}, "Brainstorm"))
    search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=4, samples=200)
    assert not search.land_engine().active
    assert lines and all(line.method == "exact" and line.exact is None for line in lines)


def test_explicit_land_caps_match_one_drop_a_turn() -> None:
    graph = build_effect_graph(deck({"Dark Depths": 4, "Thespian's Stage": 4, "Forest": 20}))
    search, lines, pruned = run_lines(graph, horizon=4, samples=200)
    copy = next(line for line in lines + pruned if line.family == "copy")
    model = copy.model
    counts = model.capped(model.counts_of({"Dark Depths": 1, "Thespian's Stage": 1, "Forest": 3}))
    assert model.possible(4, counts, counts) and not model.possible(3, counts, counts)
    assert model.possible(3, counts, counts, (2, 4))  # four lands in play on turn 3 (extra drops)
