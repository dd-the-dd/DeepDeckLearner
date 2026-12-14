from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deepdeck_examples.effect_graph import (
    analyze_effect_graph,
    build_effect_graph,
    evaluate_quantity,
)
from deepdeck_learner import matchup_analysis
from deepdeck_learner.app import create_app

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]


def deck(name: str) -> list[dict[str, Any]]:
    return [CARDS[card] for card in FIXTURE["decks"][name]]


def lands_deck(lands: int = 20) -> list[dict[str, Any]]:
    return (
        [CARDS["Island"]] * lands
        + [CARDS["Field of the Dead"]] * 4
        + [CARDS["Treasure Hunt"]] * 4
        + [CARDS["Manabond"]] * 4
        + [CARDS["Brainstorm"]] * 4
    )


def edges(graph: dict[str, Any], card: str, kind: str) -> list[dict[str, Any]]:
    return [e for e in graph["edges"] if e["provenance"]["card"] == card and e["type"] == kind]


def test_graph_is_json_and_every_edge_has_provenance_and_side() -> None:
    graph = build_effect_graph(deck("Izzet Delver"), deck("Reanimator"))
    assert json.loads(json.dumps(graph)) == graph
    assert {n["type"] for n in graph["nodes"]} >= {"card", "ability", "resource", "event", "condition", "rule"}
    for edge in graph["edges"]:
        assert edge["side"] in {"me", "opponent"}
        assert {"card", "ability", "path"} <= set(edge["provenance"])


@pytest.mark.parametrize(("lands", "expected"), [(24, 24 / 13 + 1), (32, 32 / 13 + 1)])
def test_treasure_hunt_produces_hand_cards_by_land_count(lands: int, expected: float) -> None:
    # 12 nonland cards (K): E = L / (K + 1) + 1, L counting the 4 Fields.
    graph = build_effect_graph(lands_deck(lands - 4))
    hunt = [e for e in edges(graph, "Treasure Hunt", "produces") if e["to"] == "res:me:hand" and "filter" not in e]
    assert hunt and hunt[0]["quantity"]["kind"] == "revealUntil"
    assert hunt[0]["expected"] == pytest.approx(expected, abs=1e-3)
    lands_drawn = [e for e in edges(graph, "Treasure Hunt", "produces") if "filter" in e]
    assert lands_drawn[0]["expected"] == pytest.approx(expected - 1, abs=1e-3)


def test_quantities_never_guess() -> None:
    assert evaluate_quantity({"kind": "countCards", "zone": {"kind": "hand"}}) is None
    assert evaluate_quantity({"kind": "minimum", "operands": [{"kind": "integer", "value": 2}, {"kind": "countObjects"}]}) == 2


def test_a_hand_reader_makes_a_synergy_with_treasure_hunt() -> None:
    analysis = analyze_effect_graph(build_effect_graph(lands_deck()))
    texts = [s["text"] for s in analysis["synergies"]]
    assert any(t.startswith("Treasure Hunt → Hand → Brainstorm") for t in texts)


def test_manabond_moves_lands_and_discards_the_rest() -> None:
    graph = build_effect_graph(lands_deck())
    moves = {(e["from"], e["to"]) for e in edges(graph, "Manabond", "moves")}
    assert ("res:me:hand", "res:me:lands") in moves
    assert ("res:me:hand", "res:me:graveyard") in moves
    anti = analyze_effect_graph(graph)["antiSynergies"]
    assert any(a["cards"] == ["Manabond", "Brainstorm"] for a in anti)


def test_field_triggers_on_lands_and_requires_seven_distinct_names() -> None:
    graph = build_effect_graph(lands_deck())
    assert any(e["from"] == "event:me:landEnters" for e in edges(graph, "Field of the Dead", "triggersOn"))
    condition = next(n for n in graph["nodes"] if n["type"] == "condition" and n["card"] == "Field of the Dead")
    assert "countDistinctPermanentNames" in condition["label"] and "7" in condition["label"]
    reads = [e for e in graph["edges"] if e["type"] == "reads" and e["to"] == condition["id"]]
    assert reads[0]["from"] == "res:me:lands" and reads[0]["facet"] == "distinctNames"
    assert any(e["to"] == "res:me:creatures" for e in edges(graph, "Field of the Dead", "produces"))


def test_treasure_hunt_manabond_field_chain_reaches_the_clock() -> None:
    chains = analyze_effect_graph(build_effect_graph(lands_deck()))["chains"]
    assert any(c["cards"] == ["Treasure Hunt", "Manabond", "Field of the Dead"] for c in chains)


def test_every_listed_item_carries_its_provenance() -> None:
    # The matchup page lists chains like the other items; a chain without provenance crashed it.
    analysis = analyze_effect_graph(build_effect_graph(lands_deck(), deck("Reanimator")))
    for key in ("synergies", "chains", "antiSynergies", "interactions"):
        for item in analysis[key]:
            assert isinstance(item["provenance"], list) and item["provenance"], (key, item["text"])


def test_graveyard_hate_against_reanimate_is_an_interaction() -> None:
    analysis = analyze_effect_graph(build_effect_graph(deck("Izzet Delver"), deck("Reanimator")))
    hate = [
        i for i in analysis["interactions"]
        if i["card"] == "Surgical Extraction" and i["resource"] == "res:opponent:graveyard"
    ]
    assert hate and "Reanimate" in hate[0]["threatened"]
    assert "Reanimate" in hate[0]["threatensPlan"]


def test_reliquary_tower_lifts_the_hand_size_rule() -> None:
    graph = build_effect_graph([CARDS["Reliquary Tower"], CARDS["Island"]])
    assert any(e["to"] == "rule:me:handSizeCap" for e in edges(graph, "Reliquary Tower", "affects"))


@pytest.mark.parametrize("name", ["Eldrazi", "Izzet Delver", "Reanimator"])
def test_coverage_over_the_fixture_decks(name: str) -> None:
    graph = build_effect_graph(deck(name))
    stats = analyze_effect_graph(graph)["coverage"]["bySide"]["me"]
    assert stats["mapped"] / stats["cards"] >= 0.8
    for item in graph["unmapped"]:
        assert item["path"].startswith("rules[")


def test_matchup_route_compiles_both_decks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    decks = {"a": deck("Izzet Delver"), "b": deck("Reanimator")}
    monkeypatch.setattr(
        matchup_analysis.JobManager, "_cached_playtest_deck", lambda self, v, f: (v.upper(), decks[v])
    )
    monkeypatch.setattr(
        matchup_analysis.JobManager, "_refresh_playtest_deck_rules", lambda self, url, v, cards: cards
    )
    client = TestClient(create_app(tmp_path))
    token = client.get("/api/v1/session").json()["token"]
    assert client.post("/api/v1/analysis/matchup", json={"deckA": "a", "deckB": "b"}).status_code == 403
    response = client.post(
        "/api/v1/analysis/matchup", json={"deckA": "a", "deckB": "b"}, headers={"X-DeepDeck-Token": token}
    )
    assert response.status_code == 200
    body = response.json()
    assert [d["name"] for d in body["decks"]] == ["A", "B"]
    assert body["analysis"]["interactionCount"] > 0
    missing = client.post("/api/v1/analysis/matchup", json={"deckA": "a"}, headers={"X-DeepDeck-Token": token})
    assert missing.status_code == 422


# -- permissions that cast nothing, and creatures that enter with counters ------------------------------


def counted(counts: dict[str, int], filler: str = "Swamp") -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (60 - len(cards))


DUNE = {"Karn, Argent Defender": 4, "Hexing Squelcher": 4, "Moonshadow": 4, "Slumbering Trudge": 4,
        "Phyrexian Dreadnought": 4, "Torpor Orb": 2, "Self-Destruct": 3, "Ancient Tomb": 4, "Lotus Petal": 3,
        "Forest": 8}
"""The Dune Bullies shape: Karn and Squelcher grant no free cast, Moonshadow and Trudge enter with counters."""


def routes_of(graph: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [n for n in graph["nodes"] if n["type"] == "route" and n["routeKind"] == kind]


def test_a_trigger_stopper_ward_or_cant_be_countered_is_no_free_cast() -> None:
    graph = build_effect_graph(counted(DUNE), counted({"Mole Man, Moloid Master": 4}))
    assert routes_of(graph, "permission") == []
    nodes = {n["id"]: n for n in graph["nodes"]}
    # Karn still stops enter triggers on both sides; Squelcher still protects the stack and the creatures.
    assert "perm:me:stopsEnterTriggers" in nodes and "perm:opponent:stopsEnterTriggers" in nodes
    protects = {(e["provenance"]["card"], e["protection"]) for e in graph["edges"] if e["type"] == "protects"}
    assert {("Hexing Squelcher", "cantBeCountered"), ("Hexing Squelcher", "ward")} <= protects


def test_a_cast_without_paying_permission_is_still_a_route() -> None:
    graph = build_effect_graph(counted({"Aluren": 4, "Putrid Imp": 4}))
    route = next(r for r in routes_of(graph, "permission") if r["card"] == "Putrid Imp")
    assert route["enabler"] == "Aluren" and route["deploy"]["total"] == 0


def test_entering_counters_read_from_the_replacement_ir() -> None:
    from deepdeck_examples.effect_graph.cast_profile import cast_profile

    moonshadow = cast_profile(CARDS["Moonshadow"])["enters"]
    assert moonshadow == [{"x": 0, "counters": {"-1/-1": 6}, "tapped": False, "power": -6, "delay": 0}]
    trudge = cast_profile(CARDS["Slumbering Trudge"])["enters"]
    # X binds the stun counters (three minus X) and the tapped condition (X <= 2); X = 4 adds nothing.
    assert [(o["x"], o["delay"], o["tapped"]) for o in trudge] == [(0, 3, True), (1, 2, True), (2, 1, True), (3, 0, False)]
    assert "enters" not in cast_profile(CARDS["Hexing Squelcher"])


def test_moonshadow_is_a_one_one_that_grows_from_the_graveyard() -> None:
    from deepdeck_examples.effect_graph.cast_report import card_effect

    graph = build_effect_graph(counted(DUNE))
    nodes = {n["id"]: n for n in graph["nodes"]}
    body = next(e for e in edges(graph, "Moonshadow", "produces") if e.get("printedPower"))
    assert body["printedPower"]["value"] == 7 and body["power"]["value"] == 1
    reads = edges(graph, "Moonshadow", "reads")
    assert any(e["from"] == "res:me:graveyard" for e in reads)
    effect = card_effect(graph, nodes, "me:Moonshadow")
    # Self-Destruct bins the deck's own creatures: two counters shed while it waits, not six.
    assert effect["growth"] == 2 and effect["power"] == 3
    trudge = card_effect(graph, nodes, "me:Slumbering Trudge")
    assert trudge["power"] == 6 and trudge["growth"] == 0


def test_creatures_entering_with_counters_are_no_turn_one_clock_and_dreadnought_keeps_its_stopper() -> None:
    from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
    from deepdeck_examples.effect_graph.lines import run_lines

    graph = build_effect_graph(counted(DUNE))
    _, lines, pruned = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=6)
    found = lines + pruned
    moonshadow = next(line for line in found if line.goal == ("Moonshadow",))
    trudge = next(line for line in found if line.goal == ("Slumbering Trudge",))
    # Moonshadow is a 1/1 the turn it lands (no delay per counter): the lethal clock counts its growth
    # from the events the deck produces (`factors`).
    assert moonshadow.curve[0] > 0.2
    assert moonshadow.impact < 1 and any("6 -1/-1 counters" in n for n in moonshadow.notes)
    threat = next(g for g in trudge.groups if g.role == "threat")
    # The best X: the stun counters and the extra mana trade off. Turn one only with X = 3 off Ancient Tomb
    # and two Lotus Petals, not the old 31 % of a free 6/6.
    assert trudge.curve[0] < 0.01 and threat.delay + threat.alternatives[0].cost[0] == 3
    assert any(f"(X={threat.alternatives[0].cost[0]})" in n for n in trudge.notes)
    assert not any(line.family == "permission" for line in found)
    stopper = next(line for line in found if line.family == "stopper")
    assert stopper.goal == ("Phyrexian Dreadnought",)
    assert {"Karn, Argent Defender", "Torpor Orb"} <= {a.card for g in stopper.groups for a in g.alternatives}


def test_a_land_with_a_variable_amount_of_mana_counts_one_unit() -> None:
    from deepdeck_examples.effect_graph.cast_profile import cast_profile

    # "Add X mana of any one color, where X is your devotion to that color": the amount is an expression.
    devotion = {"kind": "devotionToChosenColor", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}
    land = {"name": "Shrine", "typeLine": "Legendary Land", "rules": [
        {"kind": "manaAbility", "effects": [{"kind": "addMana", "mana": {"kind": "chooseColor", "amount": devotion}}]},
        {"kind": "manaAbility", "effects": [{"kind": "addMana", "mana": "{C}"}]}]}

    assert cast_profile(land)["mana"]["units"] == ["BCGRUW"]  # one mana: any colour or colourless


def test_a_delayed_line_is_the_undelayed_curve_shifted() -> None:
    from deepdeck_examples.effect_graph.cast_profile import cast_profile
    from deepdeck_examples.effect_graph.line_odds import (
        Alternative,
        DeckView,
        Group,
        LineModel,
        exact_curve,
        monte_carlo_curve,
    )

    cards = [{"side": "me", "name": n, "copies": k, "typeLine": c["typeLine"], "manaCost": c.get("manaCost"),
              "profile": cast_profile(c)} for n, k, c in (("Moonshadow", 4, CARDS["Moonshadow"]),
                                                         ("Swamp", 56, CARDS["Swamp"]))]
    deck_view = DeckView.from_graph_cards(cards)
    now = LineModel([Group("threat", "M", (Alternative("Moonshadow", (0, (("B", 1),))),))], deck_view, 6)
    later = LineModel([Group("threat", "M", (Alternative("Moonshadow", (0, (("B", 1),))),), delay=2)], deck_view, 6)
    base, shifted = exact_curve(now, 6), exact_curve(later, 6)
    assert shifted == [0.0, 0.0, *base[:4]]
    sampled = monte_carlo_curve(later, 6, samples=3000)
    assert sampled[:2] == [0.0, 0.0] and all(abs(a - b) < 0.03 for a, b in zip(sampled, shifted, strict=True))


def test_a_hand_with_a_delayed_threat_is_not_online_before_its_delay() -> None:
    from deepdeck_examples.effect_graph.lines import evaluate_hand

    # Nothing in the deck bins its own permanents: one counter shed, a turn after it lands.
    graph = build_effect_graph(counted({"Moonshadow": 4}))
    result = evaluate_hand(["Moonshadow", "Swamp", "Swamp", "Swamp", "Swamp", "Swamp", "Swamp"], graph)
    # Lethal turns now: online on turn 2 (cast turn 1, a counter shed), then it attacks until 20 is dealt.
    assert result["method"] == "monteCarlo" and result["lineMethod"] == "exact"
    best = result["best"]["curve"]
    assert best[:2] == [0.0, 0.0] and best[-1] == 1.0 and result["curve"][1] == 0.0
