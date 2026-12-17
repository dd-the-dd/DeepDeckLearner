"""The fast comparator and its golden cases (`deepdeck_examples.comparator`, `dependency`).

Golden cases, the conclusions a strong player gives, which the comparator must find from the
lists alone:

1. A card that removes a key piece (Surgical Extraction) is strong against a combo and weak
   against a tempo deck with a dozen interchangeable threats.
2. A 40-land deck shrugs off Wasteland and Stifle; a deck built on a few 2-mana lands does not.
3. Maze of Ith locks an aggro deck that attacks with one big creature, not one that goes wide.
"""

from __future__ import annotations

import json
from pathlib import Path

from deepdeck_examples.combat_game import NEVER, Body, clock_under_maze
from deepdeck_examples.comparator import Deck, best_verdict, card_hits, compare, maze_hits
from deepdeck_examples.dependency import after_answer, after_naming, deck_paths

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def card(name):
    return {"name": name, **{k: v for k, v in IR[name].items() if v is not None}}


def copies(name, n):
    return [card(name) for _ in range(n)]


def bear(name, power=2):
    return {"name": name, "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": power, "toughness": 2,
            "rules": []}


def filler(n, cost="{1}{U}"):
    return [{"name": f"Cantrip {i}", "typeLine": "Sorcery", "manaCost": cost, "rules": []} for i in range(n)]


def deck(name, cards):
    return Deck.read(name, cards)


TWIN = deck("Twin", copies("Splinter Twin", 4) + copies("Kiki-Jiki, Mirror Breaker", 1)
            + copies("Deceiver Exarch", 4) + copies("Pestermite", 4) + copies("Island", 20) + filler(27))
TEMPO = deck("Tempo", [bear(f"Threat {i}") for i in range(4) for _ in range(3)] + copies("Island", 20) + filler(28))
SURGICAL = card("Surgical Extraction")


def test_combo_paths_come_from_the_loops_with_substitutes():
    combo = next(p for p in deck_paths(TWIN.cards) if p.kind == "combo")
    roles = {frozenset(name for name, _ in r.cards) for r in combo.roles}
    assert roles == {frozenset({"Splinter Twin", "Kiki-Jiki, Mirror Breaker"}),
                     frozenset({"Deceiver Exarch", "Pestermite"})}
    tempo = next(p for p in deck_paths(TEMPO.cards) if p.kind == "combat")
    assert tempo.roles[0].copies == 12


def test_golden_1_removing_a_piece_hurts_combo_not_tempo():
    combo = next(d for d in TWIN.paths if d.path.kind == "combo")
    tempo = next(d for d in TEMPO.paths if d.path.kind == "combat")
    assert combo.fragility > 0.4 and combo.fragility > 2 * tempo.fragility
    assert after_naming(combo.path).residual < 0.6 < 0.85 < after_naming(tempo.path).residual
    actor = deck("Us", copies("Island", 20) + filler(39))
    assert best_verdict(card_hits(SURGICAL, actor, TWIN)) == "strong"
    assert best_verdict(card_hits(SURGICAL, actor, TEMPO)) == "weak"
    hit = after_answer(combo.path, {"counter"})
    assert hit.target in {r.label for r in combo.path.roles}


def test_golden_2_forty_lands_shrug_off_wasteland_and_stifle():
    lands = deck("Lands", copies("Verdant Catacombs", 4) + copies("Misty Rainforest", 4) + copies("Wasteland", 4)
                 + copies("Ghost Quarter", 4) + copies("Maze of Ith", 2) + copies("Thespian's Stage", 2)
                 + copies("Dark Depths", 1) + copies("Forest", 15) + copies("Mountain", 4)
                 + copies("Life from the Loam", 4) + filler(16, "{1}{G}"))
    big_lands = deck("Big lands", copies("Ancient Tomb", 4) + copies("Eldrazi Temple", 4) + copies("City of Traitors", 4)
                     + copies("Cavern of Souls", 4) + copies("Wasteland", 4) + filler(40, "{3}{C}"))
    actor = deck("Us", copies("Wasteland", 4) + copies("Stifle", 4) + copies("Polluted Delta", 8)
                 + copies("Island", 8) + filler(36))
    found = compare(actor, lands)
    hits = {h.kind: h for h in found.blanks}
    assert hits["wasteland"].verdict == hits["stifle"].verdict == "weak"
    assert hits["wasteland"].before - hits["wasteland"].after < 0.02
    big = {h.kind: h for h in compare(actor, big_lands).strengths}
    assert big["wasteland"].before - big["wasteland"].after > 0.25  # Bench Eldrazi: 75% -> 44%, strong
    assert lands.profile is not None and lands.profile.lands == 40


def test_golden_3_maze_locks_a_lone_attacker_not_a_wide_board():
    smasher = Body("Reality Smasher", 5, 5, frozenset({"trample", "haste"}))
    bears = [Body(f"Bear {i}", 2, 2) for i in range(4)]
    assert clock_under_maze([smasher], [], 20).turns == NEVER
    assert clock_under_maze(bears, [], 20).turns < NEVER
    actor = deck("Maze", copies("Maze of Ith", 4) + copies("Forest", 16) + filler(40))
    few_big = deck("Few big", copies("Reality Smasher", 4) + copies("Thought-Knot Seer", 2) + copies("Ancient Tomb", 20)
                   + filler(34))
    go_wide = deck("Go wide", [bear(f"Bear {i}") for i in range(8) for _ in range(4)] + copies("Forest", 20) + filler(8))
    lock, wide = maze_hits(actor, few_big)[0], maze_hits(actor, go_wide)[0]
    assert lock.verdict == "strong" and wide.verdict == "weak"
    assert "stops one attacker a turn" in lock.sentence()


def test_answers_read_any_target_damage_sweepers_edicts_and_chalice():
    from deepdeck_examples.dependency import answer_kinds

    for name in ("Orcish Bowmasters", "Lightning Bolt", "Wrath of the Skies", "Mogg Infestation", "Sheoldred's Edict",
                 "Massacre"):
        assert "removal" in answer_kinds(card(name)), name
    assert answer_kinds(card("Chalice of the Void")) == {"manaValueLock"}
    assert not answer_kinds(card("Reanimate")) and not answer_kinds(card("Splinter Twin"))


def test_chalice_locks_a_one_drop_deck_not_a_curve_of_threes():
    def threat(i, cost):
        return {**bear(f"Threat {i}"), "manaCost": cost}

    actor = deck("Chalice", copies("Chalice of the Void", 4) + copies("Ancient Tomb", 20) + filler(36, "{3}{C}"))
    cheap = deck("One drops", [threat(i, "{B}") for i in range(4) for _ in range(4)] + copies("Swamp", 18)
                 + filler(26, "{U}"))
    curve = deck("Threes", [threat(i, "{2}{G}") for i in range(4) for _ in range(4)] + copies("Forest", 22)
                 + filler(22, "{1}{G}"))
    lock = next(h for h in compare(actor, cheap).strengths if h.kind == "manaValueLock")
    assert lock.verdict == "strong" and lock.target == "mana value 1"
    assert "turns off 42 of One drops's spells in all, and 0 of Chalice's own" in lock.sentence()
    found = compare(actor, curve)
    assert not [h for h in found.strengths if h.kind == "manaValueLock"]


def test_dark_depths_with_stage_is_a_combo_vesuva_alone_is_not():
    """No dedicated reader: the path comes from the effect graph's copy line."""
    base = copies("Forest", 30) + copies("Life from the Loam", 4) + filler(20, "{1}{G}")
    stage = deck("Depths Stage", base + copies("Dark Depths", 2) + copies("Thespian's Stage", 4))
    vesuva = deck("Depths Vesuva", base + copies("Dark Depths", 2) + copies("Vesuva", 4))
    combo = next(d for d in stage.paths if d.path.kind == "combo")
    assert {r.label for r in combo.path.roles} == {"Dark Depths", "Thespian's Stage"}
    assert 3 <= combo.path.turn <= 6
    assert not [d for d in vesuva.paths if d.path.kind == "combo"]
    actor = deck("Us", copies("Wasteland", 4) + copies("Stifle", 4) + copies("Island", 16) + filler(36))
    found = compare(actor, stage)
    hits = {h.kind: h for h in found.strengths + found.blanks}
    assert hits["landDestruction"].verdict == "strong" and hits["landDestruction"].target == "Dark Depths"
    assert hits["wasteland"].verdict == "weak"  # its mana does not care, its win does
    assert found.outlook.startswith("combo")


def test_card_scores_follow_the_regime():
    from deepdeck_examples.comparator import card_scores

    actor = deck("Us", copies("Surgical Extraction", 4) + [bear(f"Threat {i}") for i in range(3) for _ in range(4)]
                 + copies("Island", 20) + filler(24))
    against_combo = {c.name: c for c in card_scores(actor, TWIN)}
    against_tempo = {c.name: c for c in card_scores(actor, TEMPO)}
    assert against_combo["Surgical Extraction"].score > 2 * against_tempo["Surgical Extraction"].score
    # a clock matters only in the games that are races: less against a combo on time
    assert against_combo["Threat 0"].threat < against_tempo["Threat 0"].threat
    assert "x" in against_combo["Threat 0"].why and "races" in against_combo["Threat 0"].why


def test_bullies_giant_threat_comes_from_the_graph_and_sets_the_regime():
    """Gold case: Karn / Torpor Orb + Phyrexian Dreadnought, found by the line search, no reader."""
    bullies = deck("Bullies", copies("Karn, Argent Defender", 4) + copies("Torpor Orb", 2)
                   + copies("Phyrexian Dreadnought", 4) + copies("Ancient Tomb", 4) + copies("Lotus Petal", 3)
                   + copies("City of Traitors", 2) + copies("Swamp", 16) + filler(25))
    giant = [d for d in bullies.paths if d.path.kind == "giantThreat"]
    assert giant and {r.label for r in giant[0].path.roles} == {"Karn, Argent Defender / Torpor Orb",
                                                                "Phyrexian Dreadnought"}
    actor = deck("Us", copies("Island", 20) + filler(40))
    assert compare(actor, bullies).outlook.startswith("single giant threat")
