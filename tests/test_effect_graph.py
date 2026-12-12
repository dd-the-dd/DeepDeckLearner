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
    assert any(t.startswith("Treasure Hunt → Main → Brainstorm") for t in texts)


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
