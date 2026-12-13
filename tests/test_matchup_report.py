from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deepdeck_examples.effect_graph import analyze_effect_graph, build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.cuts import (
    Answer,
    answers_of,
    draw_sources,
    feasible,
    targets_of,
)
from deepdeck_examples.effect_graph.lethal import EARLY_TURNS
from deepdeck_examples.effect_graph.lines import run_lines
from deepdeck_examples.effect_graph.matchup_report import (
    GOOD,
    build_side,
    detail_groups,
    find_cuts,
    graph_view,
    matchup_report,
    slots,
    timed_early,
)
from deepdeck_learner import matchup_analysis
from deepdeck_learner.app import create_app

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]


def card(name: str, copies: int = 1) -> dict[str, Any]:
    return {**CARDS[name], "copies": copies}


def counted(counts: dict[str, int], filler: str) -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (60 - len(cards))


def target(name: str, of: str | None = None) -> Any:
    return next(t for t in targets_of(card(of or name)) if t.name == name)


BOWMASTERS = {"Orcish Bowmasters": 1, "Lotus Petal": 4}
LANDS = {"Mole Man, Moloid Master": 1, "Dark Depths": 4, "Thespian's Stage": 4, "Breeding Pool": 4}


# -- answers and targets, from the IR --------------------------------------------------------------


def test_bowmasters_pings_once_on_entering_and_again_on_the_opponents_extra_draws() -> None:
    (ping,) = [a for a in answers_of(card("Orcish Bowmasters")) if a.effect == "damage"]
    assert ping.amount == 1 and ping.once and ping.opponent_events == ("cardDrawn",)


def test_one_damage_cannot_kill_marit_lage_but_kills_mole_man() -> None:
    (ping,) = [a for a in answers_of(card("Orcish Bowmasters")) if a.effect == "damage"]
    marit = target("Marit Lage", of="Dark Depths")
    assert marit.token and marit.toughness == 20 and "indestructible" in marit.keywords
    assert feasible(ping, marit) == (False, "1 damage can't kill Marit Lage (20/20, indestructible)")
    assert feasible(ping, marit, burst=100)[0] is False  # indestructible whatever the damage
    assert feasible(ping, target("Mole Man, Moloid Master")) == (True, "")
    assert feasible(ping, target("Dark Depths"))[0] is False  # a land is not a creature


def test_quantities_decide_damage_destroy_exile_shrink_and_counters() -> None:
    marit = target("Marit Lage", of="Dark Depths")
    assert feasible(Answer("x", "destroy"), marit)[0] is False
    assert feasible(Answer("x", "exile"), marit)[0] is True
    assert feasible(Answer("x", "shrink", 20), marit)[0] is True
    assert feasible(Answer("x", "shrink", 3), marit)[0] is False
    two = target("Zombie token", of="Field of the Dead")
    assert two.toughness == 2
    assert feasible(Answer("x", "damage", 1), two)[0] is False
    assert feasible(Answer("x", "damage", 1), two, burst=3)[0] is True  # three extra draws: three pings
    assert feasible(Answer("x", "counter"), target("Dark Depths")) == (False, "Dark Depths is not cast as a spell")
    squelcher = target("Hexing Squelcher")
    assert squelcher.uncounterable and feasible(Answer("x", "counter"), squelcher)[0] is False
    # Moonshadow enters with six -1/-1 counters: a 1/1 until it sheds them.
    assert target("Moonshadow").toughness == 1
    assert target("Murktide Regent").grows


def test_extra_draw_sources_come_from_the_deck() -> None:
    delver = draw_sources([card("Brainstorm", 4), card("Ponder", 4), card("Lightning Bolt", 4)])
    assert delver.cards == {"Brainstorm": 4, "Ponder": 4} and delver.burst == 3
    assert 0.5 < delver.probability(60, 12) < 1
    lands = draw_sources([card("Dark Depths", 4), card("Mole Man, Moloid Master", 1)])
    assert lands.cards == {} and lands.probability(60, 12) == 0.0
    assert lands.text() == "opponent has no extra draws"


# -- cuts and card values on real lines ---------------------------------------------------------------


def sides(me: dict[str, int], them: dict[str, int], *, filler_me: str = "Swamp", filler_them: str = "Forest") -> dict[str, Any]:
    out = {}
    for key, counts, filler, play in (("me", me, filler_me, True), ("opponent", them, filler_them, False)):
        cards = counted(counts, filler)
        graph = build_effect_graph(cards)
        search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), on_the_play=play, samples=300)
        out[key] = build_side(key, search, lines, cards, samples=300)
    return out


@pytest.fixture(scope="module")
def bowmasters_vs_lands() -> dict[str, Any]:
    return sides(BOWMASTERS, LANDS)


def test_bowmasters_cuts_only_mole_man_and_says_why_not_marit_lage(bowmasters_vs_lands: dict[str, Any]) -> None:
    me, them = bowmasters_vs_lands["me"], bowmasters_vs_lands["opponent"]
    cuts, misses, sources = find_cuts(me, them)
    cut_lines = {them.plans[c.line]["label"] for c in cuts if c.card == "Orcish Bowmasters"}
    assert any("Mole Man" in label for label in cut_lines)
    assert not any("Dark Depths" in label for label in cut_lines)
    assert "1 damage can't kill Marit Lage (20/20, indestructible)" in misses["Orcish Bowmasters"]
    assert sources.cards == {}


def test_a_feasible_cut_of_a_one_copy_line_is_worth_little(bowmasters_vs_lands: dict[str, Any]) -> None:
    graph = build_effect_graph(counted(BOWMASTERS, "Swamp"), counted(LANDS, "Forest"))
    report = matchup_report(bowmasters_vs_lands, analyze_effect_graph(graph, samples=200))
    row = next(r for r in report["cards"]["me"] if r["card"] == "Orcish Bowmasters")
    assert 0 < row["cutValue"] < GOOD  # it kills the one-copy Mole Man line, nothing else
    assert "Mole Man, Moloid Master (1 copy) only" in row["reason"]
    assert "Marit Lage" in row["reason"] and "opponent has no extra draws" in row["reason"]
    verdict = report["verdict"]["me"]
    assert 0 < verdict["interaction"]["share"] < 1 and verdict["interaction"]["cut"] >= 1
    assert report["verdict"]["opponent"]["vulnerability"] == verdict["interaction"]
    assert {p["id"] for p in report["plans"]["opponent"]} >= {c["line"] for c in report["cuts"] if c["side"] == "me"}


def test_slots_come_from_line_alternatives_and_cost_more_than_one_card() -> None:
    dune = {"Karn, Argent Defender": 4, "Torpor Orb": 4, "Phyrexian Dreadnought": 4, "Ancient Tomb": 4,
            "Lotus Petal": 4}
    built = sides(dune, LANDS)
    me = built["me"]
    assert ("Karn, Argent Defender", "Torpor Orb") in slots(me)
    graph = build_effect_graph(counted(dune, "Swamp"), counted(LANDS, "Forest"))
    report = matchup_report(built, analyze_effect_graph(graph, samples=200))
    slot = next(s for s in report["slots"]["me"] if s["cards"] == ["Karn, Argent Defender", "Torpor Orb"])
    singles = {r["card"]: max(r["dropEarly"]) for r in report["cards"]["me"]}
    assert max(slot["dropEarly"]) >= max(singles["Karn, Argent Defender"], singles["Torpor Orb"]) and max(slot["dropEarly"]) > 0
    assert report["earlyTurns"] == list(EARLY_TURNS) and len(slot["dropEarly"]) == len(EARLY_TURNS)


def test_card_values_read_the_plan_by_the_early_turns(bowmasters_vs_lands: dict[str, Any]) -> None:
    graph = build_effect_graph(counted(BOWMASTERS, "Swamp"), counted(LANDS, "Forest"))
    report = matchup_report(bowmasters_vs_lands, analyze_effect_graph(graph, samples=200))
    rows = {r["card"]: r for r in report["cards"]["opponent"]}
    depths, stage = rows["Dark Depths"], rows["Thespian's Stage"]
    # The Depths combo is the plan by T2-T4: blanking either half costs many points of it, on shared shuffles.
    assert max(depths["dropEarly"]) >= GOOD and max(stage["dropEarly"]) >= GOOD
    assert depths["tone"] == "good" and "without it the plan is online by T" in depths["reason"]
    assert all(0 <= d <= 1 for d in depths["dropEarly"]) and len(depths["dropEarly"]) == len(EARLY_TURNS)
    odds = bowmasters_vs_lands["opponent"].odds
    assert odds.early(odds.online) == odds.early(odds.blank(set())[1])  # nothing blanked: no drop
    # The one-copy Mole Man line comes late: its card barely moves the early plan.
    assert max(rows["Mole Man, Moloid Master"]["dropEarly"]) < max(depths["dropEarly"])
    for row in report["cards"]["me"] + report["cards"]["opponent"]:
        assert "dropMid" not in row and "dropEnd" not in row and len(row["cutEarly"]) == len(EARLY_TURNS)


def test_a_cut_answers_the_victims_early_plan_only_when_ready_in_time(bowmasters_vs_lands: dict[str, Any]) -> None:
    me, them = bowmasters_vs_lands["me"], bowmasters_vs_lands["opponent"]
    cuts = [c for c in find_cuts(me, them)[0] if c.card == "Orcish Bowmasters"]
    always = timed_early(them, cuts, None)
    never = timed_early(them, cuts, [0.0] * them.odds.horizon)
    assert len(always) == len(EARLY_TURNS) and all(v >= 0 for v in always)
    assert never == [0.0] * len(EARLY_TURNS)
    assert timed_early(them, [], None) == [0.0] * len(EARLY_TURNS)


# -- graph view and details ------------------------------------------------------------------------------


def test_graph_view_folds_abilities_into_cards_and_resources() -> None:
    graph = build_effect_graph(counted(BOWMASTERS, "Swamp"), counted(LANDS, "Forest"))
    view = graph_view(graph)
    kinds = {n["kind"] for n in view["nodes"]}
    assert kinds == {"card", "resource"}
    assert {"source": "card:me:Orcish Bowmasters", "target": "res:opponent:creatures", "kind": "cuts"} in view["edges"]
    ids = {n["id"] for n in view["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in view["edges"])
    details = detail_groups(graph)
    assert details and all(g["from"] and g["to"] for g in details)
    english = {"Hand", "Library", "Graveyard", "Exile", "Lands in play", "Creatures (clock)", "Permanents",
               "Artifacts", "Mana", "Life", "Counters", "Spells on the stack", "Extra land drops"}
    assert {g["resource"] for g in details} <= english


# -- the endpoint ------------------------------------------------------------------------------------------


def test_matchup_report_route_is_cached_by_decks_play_and_rules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    decks = {"a": counted(BOWMASTERS, "Swamp"), "b": counted(LANDS, "Forest")}
    monkeypatch.setattr(matchup_analysis.JobManager, "_cached_playtest_deck", lambda self, v, f: (v.upper(), decks[v]))
    monkeypatch.setattr(matchup_analysis.JobManager, "_refresh_playtest_deck_rules", lambda self, url, v, cards: cards)
    client = TestClient(create_app(tmp_path))
    token = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    payload = {"deckA": "a", "deckB": "b", "onThePlay": True}
    assert client.post("/api/v1/analysis/matchup/report", json=payload).status_code == 403
    first = client.post("/api/v1/analysis/matchup/report", json=payload, headers=token)
    assert first.status_code == 200
    body = first.json()
    assert body["cached"] is False and body["decks"]["me"]["name"] == "A" and body["onThePlay"] is True
    assert set(body["verdict"]) == {"me", "opponent"} and body["cards"]["me"]
    again = client.post("/api/v1/analysis/matchup/report", json=payload, headers=token).json()
    assert again["cached"] is True and again["verdict"] == body["verdict"]
    draw = client.post("/api/v1/analysis/matchup/report", json={**payload, "onThePlay": False}, headers=token).json()
    assert draw["cached"] is False and draw["onThePlay"] is False
    view = client.post("/api/v1/analysis/matchup", json=payload, headers=token).json()["view"]
    assert view["graph"]["nodes"] and view["details"] and view["images"] == {}
    missing = client.post("/api/v1/analysis/matchup/report", json={"deckA": "a"}, headers=token)
    assert missing.status_code == 422
