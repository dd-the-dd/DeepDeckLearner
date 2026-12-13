"""Engine primitives mapped generically, their exact laws, and the lines they open."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.cast_report import CastLayer, card_condition, card_effect
from deepdeck_examples.effect_graph.distributions import (
    at_least,
    hypergeometric,
    quantity_distribution,
    reveal_until,
    take_matching,
)
from deepdeck_examples.effect_graph.lines import LineSearch, analyze_lines, run_lines

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]
LAND = {"name": "Land", "typeLine": "Land"}
SPELL = {"name": "Spell", "typeLine": "Sorcery"}


def deck(counts: dict[str, int], filler: str = "Mountain") -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (60 - len(cards))


def edges(graph: dict[str, Any], card: str, kind: str | None = None) -> list[dict[str, Any]]:
    return [e for e in graph["edges"] if e["provenance"].get("card") == card and (kind is None or e["type"] == kind)]


# -- exact laws ---------------------------------------------------------------------------------------


def test_treasure_hunt_law_with_forty_lands_and_twenty_nonlands() -> None:
    law = reveal_until(stop=20, others=40)
    assert sum(law) == pytest.approx(1.0)
    expected = {2: 0.4410, 3: 0.2890, 4: 0.1874, 5: 0.1203, 6: 0.0767}  # C(40, k) / C(60, k)
    for k, p in expected.items():
        assert at_least(law, k) == pytest.approx(p, abs=5e-4)
    library = [LAND] * 40 + [SPELL] * 20
    quantity = {"kind": "revealUntil", "count": 1, "stop": {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}}
    lands = quantity_distribution(quantity, library, {"kind": "cardTypeContains", "value": "Land"})
    assert lands is not None and lands[:7] == pytest.approx(law[:7])


def test_draw_and_take_matching_laws() -> None:
    draw = quantity_distribution({"kind": "integer", "value": 3}, [LAND] * 24 + [SPELL] * 36,
                                 {"kind": "cardTypeContains", "value": "Land"})
    assert draw == pytest.approx(hypergeometric(60, 24, 3))
    mulch = {"kind": "revealTake", "count": {"kind": "integer", "value": 4}, "take": {"kind": "cardTypeContains", "value": "Land"}}
    assert quantity_distribution(mulch, [LAND] * 30 + [SPELL] * 30) == pytest.approx(hypergeometric(60, 30, 4))
    capped = take_matching(60, 30, 4, cap=1)
    assert capped == pytest.approx([hypergeometric(60, 30, 4)[0], 1 - hypergeometric(60, 30, 4)[0]])


# -- primitives -----------------------------------------------------------------------------------------


def test_land_primitives_are_mapped_generically() -> None:
    names = ["Exploration", "Summer Bloom", "Mulch", "Winding Way", "Life from the Loam", "Mystic Sanctuary",
             "Boseiju, Who Shelters All", "Mistrise Village", "Dark Depths", "Thespian's Stage", "Vesuva",
             "Manabond", "Treasure Hunt", "Mole Man, Moloid Master", "Malevolent Rumble"]
    graph = build_effect_graph([CARDS[n] for n in names])
    assert not graph["unmapped"], graph["unmapped"]
    drops = {e["provenance"]["card"]: e for e in graph["edges"] if e["to"] == "res:me:landDrops"}
    assert drops["Exploration"]["perTurn"] is True and drops["Summer Bloom"]["perTurn"] is False
    assert drops["Summer Bloom"]["quantity"]["value"] == 3
    mulch = [e for e in edges(graph, "Mulch", "produces") if e["to"] == "res:me:hand"]
    assert mulch[0]["quantity"]["kind"] == "revealTake" and mulch[0]["quantity"]["take"]["value"] == "Land"
    winding = [e for e in edges(graph, "Winding Way", "produces") if e["to"] == "res:me:hand"]
    assert {o["value"] for o in winding[0]["quantity"]["take"]["operands"]} == {"Creature", "Land"}
    assert edges(graph, "Life from the Loam", "recurs") and edges(graph, "Mystic Sanctuary", "recurs")[0]["position"] == "top"
    for card in ("Boseiju, Who Shelters All", "Mistrise Village"):
        assert edges(graph, card, "protects")[0]["protection"] == "cantBeCountered"
    assert edges(graph, "Thespian's Stage", "copies")[0]["entering"] is False
    assert edges(graph, "Vesuva", "copies")[0]["entering"] is True
    assert card_condition(graph, "me:Dark Depths") == {"kind": "counterGate", "counter": "ice"}
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert card_effect(graph, nodes, "me:Dark Depths")["power"] == 20


def test_marit_lage_needs_the_copy_and_shows_explosive_starts() -> None:
    lands = {"Dark Depths": 4, "Thespian's Stage": 4, "Exploration": 4, "Manabond": 4, "Treasure Hunt": 4,
             "Field of the Dead": 4, "Breeding Pool": 4, "Misty Rainforest": 4, "Hedge Maze": 4, "Wasteland": 4,
             "Island": 4}
    graph = build_effect_graph(deck(lands, filler="Forest"))
    search, lines, pruned = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=4, samples=300)
    depths = [line for line in lines + pruned if "Dark Depths" in line.goal]
    assert depths and all(line.family == "copy" for line in depths)  # never online by itself
    copy = depths[0]
    assert {g.role for g in copy.groups} == {"land", "copy"} and copy.curve[0] == 0.0
    report = analyze_lines(found=(search, lines, pruned))
    explosive = report["explosive"]
    assert explosive["method"] == "monteCarlo"
    ids = {m["id"]: m["p"] for m in explosive["metrics"]}
    assert set(ids) == {"lands4T2", "lands6T3", "namesPayoffT4", "copyComboT2", "copyComboT3"}
    assert 0 < ids["lands6T3"] < 1 and ids["copyComboT2"] <= ids["copyComboT3"]
    assert any("Marit Lage" in m["label"] for m in explosive["metrics"])
    assert explosive["cards"]["drops"] == ["Exploration"] and explosive["cards"]["dump"] == ["Manabond"]
    hunt = next(d for d in report["digs"] if d["card"] == "Treasure Hunt")
    assert hunt["method"] == "exact" and hunt["mean"] > 1


# -- power that does not stay: Phyrexian Dreadnought ---------------------------------------------------


def dreadnought_lines(counts: dict[str, int], horizon: int = 4, filler: str = "Mountain") -> tuple[LineSearch, list[Any]]:
    graph = build_effect_graph(deck(counts, filler))
    search, lines, pruned = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=horizon)
    return search, lines + pruned


def test_a_lone_dreadnought_is_not_a_threat() -> None:
    graph = build_effect_graph(deck({"Phyrexian Dreadnought": 4, "Ancient Tomb": 4, "Lotus Petal": 4}))
    search = LineSearch(graph)
    assert "Phyrexian Dreadnought" not in search.threats()
    effect = card_effect(graph, search.nodes, "me:Phyrexian Dreadnought")
    assert effect["power"] == 0 and effect["riderPower"] == 12
    plan = CastLayer(graph, samples=200).clock("me")["plan"]
    assert all(step["card"] != "Phyrexian Dreadnought" for step in plan)
    assert not [line for line in search.run()[0] if "Phyrexian Dreadnought" in line.goal]


def test_dreadnought_with_torpor_orb_is_a_line() -> None:
    _, lines = dreadnought_lines({"Phyrexian Dreadnought": 4, "Torpor Orb": 4, "Ancient Tomb": 4, "Lotus Petal": 4})
    line = next(line for line in lines if line.family == "stopper")
    assert line.goal == ("Phyrexian Dreadnought",) and line.curve[1] > 0.05
    assert {a.card for g in line.groups for a in g.alternatives} == {"Phyrexian Dreadnought", "Torpor Orb"}


def test_dreadnought_dying_to_stalking_vengeance_is_a_damage_line() -> None:
    _, lines = dreadnought_lines({"Phyrexian Dreadnought": 4, "Stalking Vengeance": 4, "Self-Destruct": 4,
                                  "Ancient Tomb": 4, "Lotus Petal": 4}, horizon=5)
    families = {line.family: line for line in lines}
    assert "deathTrigger" in families and "fling" in families
    assert families["fling"].curve[-1] > families["deathTrigger"].curve[-1]


def test_mono_red_bullies_pitches_a_red_card_to_blazing_shoal_not_dreadnought() -> None:
    bullies = {"Ancient Tomb": 4, "Blazing Shoal": 4, "Blood for the Blood God!": 3, "Cacophony Scamp": 4,
               "Heartfire Hero": 4, "Karn, Argent Defender": 4, "Lotus Petal": 4, "Phyrexian Dreadnought": 4,
               "Torpor Orb": 4, "Volcanic Salvo": 2}
    _, lines = dreadnought_lines(bullies)
    pump = next(line for line in lines if line.family == "pumpToDamage")
    pitch = next(g for g in pump.groups if g.role == "pitch")
    # Shoal exiles a red card: Dreadnought is colourless and never its fodder.
    assert "Phyrexian Dreadnought" not in pitch.cards() and "Blood for the Blood God!" in pitch.cards()
    assert set(pump.goal) == {"Cacophony Scamp", "Heartfire Hero"} and pump.curve[-1] > 0.05
    assert any(line.family == "stopper" for line in lines)


def test_dune_bullies_draws_twelve_with_lifes_legacy() -> None:
    _, lines = dreadnought_lines({"Phyrexian Dreadnought": 4, "Life's Legacy": 2, "Momentous Fall": 1,
                                  "Ancient Tomb": 4, "Lotus Petal": 3}, filler="Forest")
    line = next(line for line in lines if line.family == "powerToCards")
    assert {"Life's Legacy", "Momentous Fall"} <= {a.card for g in line.groups for a in g.alternatives}
    assert line.impact <= 0.5  # card advantage, not a win
    assert any("draws 12" in note for note in line.notes) and line.curve[1] > 0.01
