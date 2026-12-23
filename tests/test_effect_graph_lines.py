from __future__ import annotations

import json
import random
import time
from collections import Counter
from math import comb
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.cast_profile import cast_profile
from deepdeck_examples.effect_graph.hands import HandEvaluator
from deepdeck_examples.effect_graph.line_odds import (
    Alternative,
    DeckView,
    Group,
    LineModel,
    exact_curve,
    monte_carlo_curve,
)
from deepdeck_examples.effect_graph.lines import LineSearch, analyze_lines, evaluate_hand, run_lines
from deepdeck_learner import matchup_analysis
from deepdeck_learner.app import create_app

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]
REANIMATOR = {
    "Underground Sea": 3, "Bayou": 1, "Undercity Sewers": 1, "Underground Mortuary": 1, "Polluted Delta": 2,
    "Marsh Flats": 1, "Bloodstained Mire": 2, "Verdant Catacombs": 1, "Swamp": 2,
    "Entomb": 4, "Reanimate": 4, "Animate Dead": 3, "Dark Ritual": 4, "Lotus Petal": 4, "Unmask": 4,
    "Cabal Therapy": 3, "Putrid Imp": 2, "Stitcher's Supplier": 2, "Chain of Smog": 2, "Show and Tell": 2,
    "Spoils of the Vault": 2, "Goryo's Vengeance": 2, "Griselbrand": 2, "Atraxa, Grand Unifier": 2,
    "Koma, World-Eater": 1, "Borborygmos Enraged": 1, "Witherbloom Apprentice": 2,
}
"""A 60-card Legacy Reanimator list built from the compiled IR fixture."""


def reanimator() -> list[dict[str, Any]]:
    return [CARDS[name] for name, n in REANIMATOR.items() for _ in range(n)]


def synthetic(**copies: int) -> list[dict[str, Any]]:
    """Graph card entries: `Mountain`/`Tomb` are lands, other names are {0} sorceries."""
    cards = []
    for name, n in copies.items():
        if name == "Mountain":
            definition = {"name": name, "typeLine": "Basic Land — Mountain", "rules": []}
        elif name == "Tomb":
            definition = {"name": name, "typeLine": "Land", "rules": [
                {"kind": "manaAbility", "effects": [{"kind": "addMana", "mana": "{C}{C}"}]}]}
        else:
            definition = {"name": name, "typeLine": "Sorcery", "manaCost": "{2}" if name == "Spell" else "", "rules": []}
        cards.append({"side": "me", "name": name, "copies": n, "typeLine": definition["typeLine"],
                      "manaCost": definition.get("manaCost"), "profile": cast_profile(definition)})
    return cards


def piece(name: str, cost: tuple[int, tuple[tuple[str, int], ...]] = (0, ())) -> Group:
    return Group("threat", name, (Alternative(name, cost),))


def at_least_all(n: int, *groups: int, deck: int = 60) -> float:
    """P(at least one card of each group among n cards), by inclusion-exclusion."""
    total = 0.0
    for mask in range(1 << len(groups)):
        missing = sum(g for i, g in enumerate(groups) if mask >> i & 1)
        total += (-1) ** bin(mask).count("1") * comb(deck - missing, n) / comb(deck, n)
    return total


# -- exact odds -------------------------------------------------------------------------------


def test_two_card_combo_beats_four_one_ofs_and_the_one_ofs_are_pruned() -> None:
    cards = synthetic(A=4, B=4, W=1, X=1, Y=1, Z=1, Mountain=20, Other=28)
    deck = DeckView.from_graph_cards(cards)
    combo = exact_curve(LineModel([piece("A"), piece("B")], deck, 4), 4)
    singles = exact_curve(LineModel([piece(c) for c in "WXYZ"], deck, 4), 4)
    for turn in range(1, 5):
        n = 6 + turn
        assert combo[turn - 1] == pytest.approx(at_least_all(n, 4, 4), abs=1e-6)
        assert singles[turn - 1] == pytest.approx(comb(56, n - 4) / comb(60, n), abs=1e-6)
    assert combo[3] > 0.25 and singles[3] < 0.001

    class Fixed(LineSearch):
        def starts(self) -> list[Any]:
            return [self._node(("A",), "test", (piece("A"), piece("B")), (), 1.0),
                    self._node(("W",), "test", tuple(piece(c) for c in "WXYZ"), (), 1.0)]

    graph = {"nodes": [], "edges": [], "cards": cards}
    lines, pruned = Fixed(graph, horizon=4).run()
    assert [line.goal for line in lines] == [("A",)]
    assert [line.goal for line in pruned] == [("W",)]
    assert pruned[0].reason == "4 piece(s), 4 of them single copies: 0.0% by turn 4"


def test_two_mana_on_turn_one_with_ancient_tomb_or_turn_two_with_two_lands() -> None:
    deck = DeckView.from_graph_cards(synthetic(Tomb=4, Mountain=16, Spell=4, Other=36))
    model = LineModel([piece("Spell", (2, ()))], deck, 4)
    curve = exact_curve(model, 4)

    def by_hand(n: int, turn: int) -> float:
        # Sum over (spells, tombs, mountains) seen: multivariate hypergeometric.
        p = 0.0
        for s in range(1, 5):
            for t in range(0, 5):
                for m in range(0, 17):
                    rest = n - s - t - m
                    if rest < 0:
                        continue
                    lands = min(turn, t + m)
                    mana = 2 * min(t, lands) + (lands - min(t, lands))
                    if mana >= 2:
                        p += comb(4, s) * comb(4, t) * comb(16, m) * comb(36, rest)
        return p / comb(60, n)

    turn_one = at_least_all(7, 4, 4)  # the spell and Ancient Tomb in the opening hand
    assert curve[0] == pytest.approx(turn_one, abs=1e-6)
    assert curve[1] == pytest.approx(by_hand(8, 2), abs=1e-6)
    assert curve[1] > curve[0] + 0.2  # the second land drop (and one more card) is most of turn 2

    rng = random.Random(7)
    library = ["Tomb"] * 4 + ["Mountain"] * 16 + ["Spell"] * 4 + ["Other"] * 36
    hits = [0, 0]
    samples = 20000
    for _ in range(samples):
        rng.shuffle(library)
        for turn in (1, 2):
            seen = Counter(library[:6 + turn])
            lands = min(turn, seen["Tomb"] + seen["Mountain"])
            mana = lands + (1 if seen["Tomb"] and lands else 0)
            if seen["Spell"] and mana >= 2:
                hits[turn - 1] += 1
    assert curve[0] == pytest.approx(hits[0] / samples, abs=0.01)
    assert curve[1] == pytest.approx(hits[1] / samples, abs=0.01)
    assert monte_carlo_curve(model, 2, samples=6000) == pytest.approx(curve[:2], abs=0.015)


def test_a_group_is_any_of_its_alternatives() -> None:
    deck = DeckView.from_graph_cards(synthetic(Reanimate=4, Goryos=2, Exhume=4, Mountain=20, Other=30))
    group = Group("reanimation", "réanimation", (Alternative("Reanimate"), Alternative("Goryos"), Alternative("Exhume")))
    curve = exact_curve(LineModel([group], deck, 4), 4)
    for turn in range(1, 5):
        assert curve[turn - 1] == pytest.approx(1 - comb(50, 6 + turn) / comb(60, 6 + turn), abs=1e-6)


def test_a_setup_turn_matches_its_monte_carlo() -> None:
    cards = synthetic(Entomb=4, Reanimate=4, Mountain=16, Other=36)
    deck = DeckView.from_graph_cards(cards)
    red = (0, (("R", 1),))
    model = LineModel([Group("binner", "Entomb", (Alternative("Entomb", red),), phase="setup"),
                       Group("reanimation", "Reanimate", (Alternative("Reanimate", red),))], deck, 4)
    curve = exact_curve(model, 4)
    assert curve[0] == 0.0  # two red mana on turn 1 needs two lands
    assert monte_carlo_curve(model, 4, samples=12000) == pytest.approx(curve, abs=0.012)


def test_a_line_with_too_many_count_vectors_is_sampled(monkeypatch: pytest.MonkeyPatch) -> None:
    from deepdeck_examples.effect_graph import line_odds

    deck = DeckView.from_graph_cards(synthetic(Tomb=4, Mountain=16, Spell=4, Other=36))
    model = LineModel([piece("Spell", (2, ()))], deck, 4)
    exact = exact_curve(model, 4)
    monkeypatch.setattr(line_odds, "MAX_STATES", 5)

    sampled = exact_curve(LineModel([piece("Spell", (2, ()))], deck, 4), 4)
    assert sampled == monte_carlo_curve(model, 4, samples=line_odds.FALLBACK_SAMPLES)
    assert sampled == pytest.approx(exact, abs=0.02)


def test_land_options_with_many_kinds_of_land_are_every_pick() -> None:
    """The kind-by-kind land options equal the walk of every pick (a Commander list: many kinds)."""
    import itertools
    from types import SimpleNamespace

    from deepdeck_examples.effect_graph.line_odds import DrawClass

    def every_pick(model: Any, lands: list[tuple[int, int, int]], played: int) -> list[tuple[str, ...]]:
        options = set()
        for pick in itertools.product(*[range(f, n + 1) for _, n, f in lands]):
            if sum(pick) != played:
                continue
            units: list[str] = []
            tapped = [model.classes[i].land for (i, _, _), k in zip(lands, pick, strict=True)
                      if k and model.classes[i].tapped]
            untapped = any(k and not model.classes[i].tapped for (i, _, _), k in zip(lands, pick, strict=True))
            for (i, _, _), k in zip(lands, pick, strict=True):
                units += list(model.classes[i].land) * k
            if tapped and not untapped:
                for unit in tapped[0]:
                    units.remove(unit)
            options.add(tuple(sorted(units)))
        return sorted(options) or [()]

    rng = random.Random(11)
    kinds = [("W",), ("U",), ("WU",), ("C",), ("G", "G"), ("WUG",)]
    for _ in range(400):
        classes = [DrawClass(f"k{j}", (f"k{j}",), 4, 4, rng.choice(kinds), rng.random() < 0.4)
                   for j in range(rng.randint(1, 6))]
        model = SimpleNamespace(classes=classes)
        lands = [(j, rng.randint(1, 4), 0) for j in range(len(classes))]
        if rng.random() < 0.3:
            lands[0] = (0, lands[0][1], 1)
        played = min(rng.randint(1, 6), sum(n for _, n, _ in lands))
        found = sorted(tuple(o) for o in LineModel._land_options(model, lands, played))  # type: ignore[arg-type]
        assert found == every_pick(model, lands, played)


# -- the search on real lists ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def reanimator_lines() -> tuple[Any, list[Any], list[Any]]:
    graph = build_effect_graph(reanimator())
    started = time.monotonic()
    found = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=4)
    assert time.monotonic() - started < 30
    return found


def test_reanimator_search_finds_entomb_then_reanimate_first(reanimator_lines: tuple[Any, list[Any], list[Any]]) -> None:
    search, lines, pruned = reanimator_lines
    top = lines[0]
    roles = {g.role: set(g.cards()) for g in top.groups}
    assert roles["binner"] == {"Entomb"}
    assert roles["reanimation"] == {"Reanimate", "Animate Dead", "Goryo's Vengeance"}  # the OR over reanimation spells
    assert {"Griselbrand", "Atraxa, Grand Unifier"} <= set(top.goal)
    assert top.method == "exact" and 0.15 < top.curve[1] < 0.3 and top.curve[3] > top.curve[1]
    reanimate_only = LineModel([g if g.role != "reanimation" else
                                Group(g.role, g.label, tuple(a for a in g.alternatives if a.card == "Reanimate"))
                                for g in top.groups], search.deck, search.horizon)
    assert exact_curve(reanimate_only, 4)[3] < top.curve[3]
    assert any("Show and Tell" in g.cards() for line in lines for g in line.groups)
    hard = next(line for line in pruned if line.goal == ("Griselbrand",))
    assert hard.reason.startswith("mana: {4}{B}{B}{B}{B}")
    assert search.expanded < 50


def test_known_hands_against_the_reanimator_lines(reanimator_lines: tuple[Any, list[Any], list[Any]]) -> None:
    search, lines, _ = reanimator_lines
    # Cards that are no threat by themselves (Stitcher's Supplier is a 1/1: a small clock now).
    blanks = ["Spoils of the Vault", "Spoils of the Vault", "Unmask", "Unmask"]
    # Entomb on turn 1 with the Sea, Reanimate on turn 2 with the same Sea: the fatty attacks from turn 3
    # until the opponent is dead (lethal turns now, to turn 10).
    result = evaluate_hand(["Underground Sea", "Entomb", "Reanimate", *blanks], found=(search, lines))
    assert result["lineMethod"] == "exact" and len(result["curve"]) == 10
    first = result["curve"].index(1.0)
    # Before it only a lucky draw (Dark Ritual for a turn-1 Reanimate) kills: well under 1%.
    assert max(result["curve"][:first]) < 0.01 and first >= 3
    assert result["verdict"] == "keep"
    # A Dark Ritual makes it a turn-1 line: lethal a turn earlier.
    ritual = evaluate_hand(["Underground Sea", "Entomb", "Reanimate", "Dark Ritual", *blanks[:3]], found=(search, lines))
    assert ritual["curve"][first - 1] == 1.0
    evaluator = HandEvaluator(search, lines[:8], samples=4000)
    weak = ["Underground Sea", "Swamp", "Bayou", *blanks]
    exact = evaluator.evaluate(weak)["curve"]
    assert exact[:3] == [0.0] * 3 and 0.0 < exact[-1] < 0.8
    assert evaluator._union_monte_carlo(Counter(weak)) == pytest.approx(exact, abs=0.03)
    with pytest.raises(ValueError, match="not in the deck"):
        evaluate_hand(["Island", *blanks, "Swamp", "Swamp"], found=(search, lines))


def test_report_lists_lines_pruned_lines_and_hand_profiles(reanimator_lines: tuple[Any, list[Any], list[Any]]) -> None:
    report = analyze_lines(found=reanimator_lines)
    json.dumps(report)
    first = report["lines"][0]
    assert first["mana"]["text"] == "Setup: {B} · Deploy: {B}"
    assert first["pieces"][0]["alternatives"][0]["copies"] > 0 and len(first["curve"]) == 4
    assert report["pruned"] and all(p["reason"] for p in report["pruned"])
    keep = report["profiles"]["keep"][0]
    assert "Entomb" in keep["cards"] and keep["turn"] is not None and keep["turn"] >= 3  # its lethal turn
    assert any(m["verdict"] == "mulligan" for m in report["profiles"]["mulligan"])
    assert report["profiles"]["baseline"]["mulligan6"][-1] <= report["profiles"]["baseline"]["random7"][-1] + 0.03


def test_field_of_the_dead_condition_is_simulated_and_islands_never_reach_seven_names() -> None:
    deck = [CARDS["Island"]] * 20 + [CARDS["Field of the Dead"]] * 4 + [CARDS["Treasure Hunt"]] * 4 \
        + [CARDS["Manabond"]] * 4 + [CARDS["Brainstorm"]] * 28
    graph = build_effect_graph(deck)
    report = analyze_lines(graph, chains=chains(GraphIndex(graph)), samples=400)
    field = [p for p in report["pruned"] if "Field of the Dead" in p["goal"]]
    assert field and all(p["method"] == "monteCarlo" for p in field)
    assert any("different land names" in p["reason"] for p in field)


# -- endpoints ------------------------------------------------------------------------------------


def test_lines_and_hand_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(matchup_analysis.JobManager, "_cached_playtest_deck", lambda self, v, f: (v.upper(), reanimator()))
    monkeypatch.setattr(matchup_analysis.JobManager, "_refresh_playtest_deck_rules", lambda self, url, v, cards: cards)
    client = TestClient(create_app(tmp_path))
    token = client.get("/api/v1/session").json()["token"]
    headers = {"X-DeepDeck-Token": token}
    assert client.post("/api/v1/analysis/lines", json={"deck": "r"}).status_code == 403
    lines = client.post("/api/v1/analysis/lines", json={"deck": "r", "horizon": 4}, headers=headers)
    assert lines.status_code == 200
    assert lines.json()["deck"]["name"] == "R" and lines.json()["onThePlay"]["lines"]
    assert lines.json()["onTheDraw"]["params"]["onThePlay"] is False
    assert lines.json()["onTheDraw"]["lines"][0]["curve"][0] >= lines.json()["onThePlay"]["lines"][0]["curve"][0]
    hand = ["Underground Sea", "Entomb", "Reanimate", "Spoils of the Vault", "Spoils of the Vault", "Unmask", "Unmask"]
    response = client.post("/api/v1/analysis/hand", json={"deck": "r", "hand": hand, "horizon": 4}, headers=headers)
    assert response.status_code == 200
    assert response.json()["curve"][-1] == 1.0 and response.json()["verdict"] == "keep"
    short = client.post("/api/v1/analysis/hand", json={"deck": "r", "hand": hand[:3]}, headers=headers)
    assert short.status_code == 422
    bad = client.post("/api/v1/analysis/lines", json={"deck": "r", "horizon": 12}, headers=headers)
    assert bad.status_code == 422


def test_a_deck_smaller_than_the_cards_seen_is_seen_whole() -> None:
    # nine cards: all seen by turn 3 on the play, none left to draw on turns 4 and 5
    deck = DeckView({"Key": 1, "Blank": 8})
    curve = exact_curve(LineModel([piece("Key")], deck, 5), 5)
    assert curve == pytest.approx([7 / 9, 8 / 9, 1.0, 1.0, 1.0], abs=1e-6)
    # fewer cards than an opening hand
    assert exact_curve(LineModel([piece("Key")], DeckView({"Key": 1, "Blank": 3}), 3), 3) == [1.0, 1.0, 1.0]
    # a line set up the turn before its deploy: the sampled and the exact curves agree
    lands = DeckView({"Key": 1, "Lock": 1, "Field": 3, "Blank": 4}, lands={"Field": ("R",)})
    setup = Group("enabler", "Lock", (Alternative("Lock", (2, ())),), phase="setup")
    staged = LineModel([piece("Key", (3, ())), setup], lands, 6)
    exact = exact_curve(staged, 6)
    assert exact[-1] == 1.0
    assert monte_carlo_curve(staged, 6, samples=6000) == pytest.approx(exact, abs=0.03)
