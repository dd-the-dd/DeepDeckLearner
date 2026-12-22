"""The lethal layer: deploying a threat installs a clock, the opponent is dead on the turn their life is gone.

All from IR fixtures (`tests/fixtures/card_ir.json`, compiled by the Engine): clocks vs a deterministic kill,
cumulative threats, blockers, and locks (a type change plus an artifact prohibition, Blood Moon, Aluren).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph import analyze_effect_graph, build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.lethal import (
    LETHAL_HORIZON,
    Body,
    Clock,
    Defense,
    Phase,
    Threat,
    alone_curve,
    keywords_of,
    lethal_curve,
    threat_of,
)
from deepdeck_examples.effect_graph.lines import run_lines
from deepdeck_examples.effect_graph.locks import lock_effects, locked_view
from deepdeck_examples.effect_graph.matchup_report import build_side, matchup_report

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]
# an invented land that makes {C}, for a deck whose spells cost {C}
CARDS["Barrens"] = {"name": "Barrens", "typeLine": "Land", "manaCost": "", "rules": [
    {"kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
     "effects": [{"kind": "addMana", "mana": "{C}", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}


def counted(counts: dict[str, int], filler: str, size: int = 60) -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (size - len(cards))


def searched(counts: dict[str, int], filler: str, *, play: bool = True, samples: int = 300) -> Any:
    cards = counted(counts, filler)
    graph = build_effect_graph(cards)
    return run_lines(graph, chains=chains(GraphIndex(graph)), on_the_play=play, samples=samples, definitions=cards)


def line_of(found: Any, goal: str) -> Any:
    return next(line for line in found[1] if goal in line.goal)


ELDRAZI = {"Thought-Knot Seer": 4, "Reality Smasher": 4, "Wastescape Battlemage": 4, "Eldrazi Temple": 4,
           "Ancient Tomb": 4, "Eldrazi Linebreaker": 4}
LANDS = {"Dark Depths": 4, "Thespian's Stage": 4, "Breeding Pool": 4}


# -- one line: a clock is not a kill -----------------------------------------------------------------------


def test_keywords_come_from_groups_too() -> None:
    assert {"trample", "haste"} <= keywords_of(CARDS["Reality Smasher"]["rules"])


def test_marit_lage_kills_on_its_first_attack_and_a_two_power_clock_never_does_alone() -> None:
    lands = searched(LANDS, "Forest")
    copy = threat_of(lands[0], line_of(lands, "Dark Depths"))
    assert copy.kind == "kill" and copy.bodies[0].power == 20 and "flying" in copy.bodies[0].keywords
    assert copy.hit == 1 and copy.offset() == 1  # made on turn T, attacks for 20 on T + 1
    eldrazi = searched(ELDRAZI, "Forest")
    smasher = threat_of(eldrazi[0], line_of(eldrazi, "Reality Smasher"))
    assert smasher.kind == "clock" and smasher.hit == 0 and smasher.offset() == 3  # haste: 5 x 4 hits
    battlemage = threat_of(eldrazi[0], line_of(eldrazi, "Wastescape Battlemage"))
    assert battlemage.kind == "clock" and battlemage.offset() is None  # 2 a turn: lethal T11 at best
    assert "lethal T11 unopposed (10 hits)" in battlemage.text(1)
    assert alone_curve(eldrazi[0], line_of(eldrazi, "Wastescape Battlemage"), battlemage) == [0.0] * LETHAL_HORIZON


def test_alone_curve_is_the_online_curve_shifted_by_the_hits_it_needs() -> None:
    eldrazi = searched(ELDRAZI, "Forest")
    line = line_of(eldrazi, "Thought-Knot Seer")
    threat = threat_of(eldrazi[0], line)
    assert threat.offset() == 5  # summoning sick, then 4 a turn for five turns
    curve = alone_curve(eldrazi[0], line, threat)
    assert curve[:5] == [0.0] * 5 and curve[5] == pytest.approx(line.curve[0], abs=1e-4)
    assert curve[9] == pytest.approx(line.curve[4], abs=1e-4)


def test_dreadnought_kept_by_a_stopper_needs_two_hits_and_card_draw_is_no_damage() -> None:
    dune = searched({"Phyrexian Dreadnought": 4, "Torpor Orb": 4, "Life's Legacy": 4, "Ancient Tomb": 4,
                     "Lotus Petal": 4}, "Swamp")
    kept = next(line for line in dune[1] if line.family == "stopper")
    threat = threat_of(dune[0], kept)
    assert threat.kind == "clock" and threat.per_turn == 12 and "trample" in threat.bodies[0].keywords
    assert threat.offset() == 2
    draw = next(line for line in dune[1] if line.family == "powerToCards")
    drawn = threat_of(dune[0], draw)
    assert drawn.kind == "advantage" and drawn.cards == 12 and drawn.offset() is None


# -- the deck: threats add up, each counted once ----------------------------------------------------------


def test_cumulative_clock_beats_every_line_alone_and_counts_a_threat_once() -> None:
    search, lines, _ = searched(ELDRAZI, "Forest")
    clock = Clock(search, lines)
    import random

    rng = random.Random(3)
    library = [n for n, k in search.deck.copies.items() for _ in range(k)]
    turns = []
    for _ in range(300):
        rng.shuffle(library)
        turns.append(clock.lethal(clock.row(library), library).turn)
    deck = lethal_curve(turns)
    best_alone = max(alone_curve(search, line, clock.threats[i])[-1] for i, line in enumerate(lines))
    assert deck[-1] > best_alone + 0.1
    # Two lines with the same goal and one copy seen: one body, not two.
    battlemage = Threat(0, "Wastescape Battlemage", "hardCast", (Body("Wastescape Battlemage", 2, 2),))
    twice = Clock(search, [])
    twice.threats = [battlemage, Threat(1, "Wastescape Battlemage", "alternativeCost", battlemage.bodies)]
    order = ["Wastescape Battlemage"] + ["Forest"] * 59
    out = twice.lethal([1, 1], order, full=True)
    assert len(out.deploys) == 1 and out.turn is None


def test_blockers_slow_a_ground_clock_but_not_a_flier() -> None:
    clock = Clock(searched(ELDRAZI, "Forest")[0], [])
    smasher = Threat(0, "Reality Smasher", "hardCast", (Body("Reality Smasher", 5, 5, frozenset({"haste"})),), hit=0)
    marit = Threat(1, "Dark Depths", "copy", (Body("Marit Lage", 20, 20, frozenset({"flying", "indestructible"})),),
                   unique=True)
    order = ["Forest"] * 60
    clock.threats = [smasher]
    assert clock.lethal([2], order).turn == 5
    walls = [(1, Body("Wall", 0, 6)), (1, Body("Wall", 0, 6))]
    assert clock.lethal([2], order, defense=Defense(blockers=list(walls))).turn is None
    chumps = [(1, Body("Zombie", 2, 2)), (2, Body("Zombie", 2, 2))]
    assert clock.lethal([2], order, defense=Defense(blockers=chumps)).turn == 7  # two chump blocks
    clock.threats = [marit]
    assert clock.lethal([3], order, defense=Defense(blockers=list(walls))).turn == 4


def test_an_attack_tax_and_removal_reduce_the_clock() -> None:
    clock = Clock(searched(ELDRAZI, "Forest")[0], [])
    seer = Threat(0, "Thought-Knot Seer", "hardCast", (Body("Thought-Knot Seer", 4, 4),))
    clock.threats = [seer]
    order = ["Thought-Knot Seer"] + ["Forest"] * 59
    free = clock.lethal([2], order).turn
    assert free == 7  # sick on T2, then 4 a turn from T3
    two = ["Thought-Knot Seer"] * 2 + ["Forest"] * 58
    assert clock.lethal([2], two).turn == 5  # the second copy lands on T3: 4 + 8 + 8
    maze = clock.lethal([2], order, defense=Defense(taxes=[(1, None)])).turn
    assert maze is None
    from deepdeck_examples.effect_graph.lethal import Removal

    bolt = Removal("Swords", "exile", frozenset({"Thought-Knot Seer"}), 1.0, 1)
    removed = clock.lethal([2], order, defense=Defense(removal=[(2, bolt)]))
    assert removed.turn is None or removed.turn > free


def test_a_lock_phase_stops_new_threats_but_not_the_creatures_already_in_play() -> None:
    clock = Clock(searched(ELDRAZI, "Forest")[0], [])
    smasher = Threat(0, "Reality Smasher", "hardCast", (Body("Reality Smasher", 5, 5, frozenset({"haste"})),), hit=0)
    clock.threats = [smasher]
    order = ["Reality Smasher"] * 4 + ["Forest"] * 56
    before = [Phase(1, [smasher], [2]), Phase(3, [], [])]
    assert clock.lethal([2], order, phases=before).turn == 5  # deployed T2, keeps attacking under the lock
    late = [Phase(1, [smasher], [2]), Phase(2, [], [])]
    assert clock.lethal([2], order, phases=late).turn is None


# -- locks ------------------------------------------------------------------------------------------------------


def test_lock_effects_are_read_from_the_ir() -> None:
    (change,) = lock_effects(CARDS["Mycosynth Lattice"])
    assert change.kind == "typeChange" and change.value == "Artifact"
    (ouphe,) = lock_effects(CARDS["Collector Ouphe"])
    assert ouphe.kind == "prohibit" and not ouphe.exempt_mana
    (moon,) = lock_effects(CARDS["Blood Moon"])
    assert moon.kind == "landSubtype" and moon.value == "Mountain"
    (sphere,) = lock_effects(CARDS["Trinisphere"])
    assert sphere.kind == "minimumCost" and sphere.value == 3


def test_lattice_and_ouphe_stop_every_land_but_not_a_spirit_guide() -> None:
    search, _, _ = searched({"Reality Smasher": 4, "Simian Spirit Guide": 4, "Lotus Petal": 4,
                             "Eldrazi Temple": 4}, "Forest")
    effects = lock_effects(CARDS["Mycosynth Lattice"]) + lock_effects(CARDS["Collector Ouphe"])
    locked = locked_view(search, effects)
    assert all(not units for units in locked.deck.lands.values())
    assert "Simian Spirit Guide" in locked.deck.oneshot and "Lotus Petal" not in locked.deck.oneshot
    assert "your lands stop producing mana" in locked.words
    ouphe_only = locked_view(search, lock_effects(CARDS["Collector Ouphe"]))
    assert ouphe_only.deck.lands["Forest"] and "Lotus Petal" not in ouphe_only.deck.oneshot


def test_blood_moon_turns_nonbasics_into_mountains_and_kills_their_abilities() -> None:
    search, _, _ = searched(LANDS, "Forest")
    locked = locked_view(search, lock_effects(CARDS["Blood Moon"]))
    assert locked.deck.lands["Breeding Pool"] == ("R",) and locked.deck.lands["Forest"] == search.deck.lands["Forest"]
    assert {"Dark Depths", "Thespian's Stage"} <= locked.dead


def sides(me: dict[str, int], filler_me: str, them: dict[str, int], filler_them: str) -> dict[str, Any]:
    out = {}
    for key, counts, filler, play in (("me", me, filler_me, True), ("opponent", them, filler_them, False)):
        cards = counted(counts, filler)
        graph = build_effect_graph(cards)
        search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), on_the_play=play, samples=300,
                                     definitions=cards)
        out[key] = build_side(key, search, lines, cards, samples=300)
    return out


def report(me: dict[str, int], filler_me: str, them: dict[str, int], filler_them: str) -> dict[str, Any]:
    built = sides(me, filler_me, them, filler_them)
    graph = build_effect_graph(counted(me, filler_me), counted(them, filler_them))
    return matchup_report(built, analyze_effect_graph(graph, samples=200))


LATTICE = {"Mycosynth Lattice": 4, "Collector Ouphe": 4, "Lotus Petal": 4, "Ancient Tomb": 8, "Eldrazi Temple": 4}
STOMPY = {"Reality Smasher": 4, "Thought-Knot Seer": 4}


@pytest.fixture(scope="module")
def lattice_vs_stompy() -> dict[str, Any]:
    return report(STOMPY, "Barrens", LATTICE, "Forest")


def test_lattice_lock_is_a_win_on_its_assembly_turn_when_i_have_no_out(lattice_vs_stompy: dict[str, Any]) -> None:
    lock = next(lock for lock in lattice_vs_stompy["verdict"]["me"]["locks"] if "Mycosynth Lattice" in lock["label"])
    assert lock["kind"] == "lock" and "your lands stop producing mana" in lock["text"]
    assert "no out once it is in play" in lock["text"] and lock["outLines"] == []
    assert lock["wins"] > 0 and lock["assembled"] > lock["wins"]  # my threats already in play still kill
    their = next(p for p in lattice_vs_stompy["plans"]["opponent"] if p.get("kind") == "lock" and "Lattice" in p["label"])
    assert their["id"] == lock["line"]
    pieces = {r["card"]: r for r in lattice_vs_stompy["cards"]["opponent"]}
    assert any(i["kind"] == "lock" for i in pieces["Mycosynth Lattice"].get("interactions") or [])
    # Their lethal curve counts the lock wins: they never attack, yet they win.
    assert lattice_vs_stompy["verdict"]["opponent"]["consistency"] >= lock["wins"] - 1e-9


def test_a_spirit_guide_is_an_out_line_to_the_lattice_lock(lattice_vs_stompy: dict[str, Any]) -> None:
    out = report({**STOMPY, "Simian Spirit Guide": 4, "Dragon's Rage Channeler": 4}, "Barrens", LATTICE, "Forest")
    lock = next(lock for lock in out["verdict"]["me"]["locks"] if "Mycosynth Lattice" in lock["label"])
    channeler = next(o for o in lock["outLines"] if "Dragon's Rage Channeler" in o["label"])
    assert channeler["out"] == "clock" and channeler["curve"][-1] > 0  # cast with the Guide's {R} from hand
    assert "outs: Dragon's Rage Channeler" in lock["text"]
    before = next(lock for lock in lattice_vs_stompy["verdict"]["me"]["locks"] if "Mycosynth Lattice" in lock["label"])
    assert lock["wins"] < before["wins"]


def test_aluren_with_no_answer_wins_when_assembled() -> None:
    aluren = {"Aluren": 4, "Eldrazi Linebreaker": 4, "Glaring Fleshraker": 4, "Stitcher's Supplier": 4,
              "Putrid Imp": 4, "Bayou": 8}
    out = report({"Griselbrand": 4}, "Swamp", aluren, "Forest")
    engines = [lock for lock in out["verdict"]["me"]["locks"] if lock["kind"] == "engine"]
    assert engines and engines[0]["wins"] > 0 and "no answer" in engines[0]["text"]


MOON = {"Blood Moon": 4, "Phyrexian Dreadnought": 4, "Torpor Orb": 4, "Lotus Petal": 4, "Ancient Tomb": 4}


def test_blood_moon_out_is_a_line_searched_under_the_moon() -> None:
    """The real case: a nonbasic lands deck under Blood Moon; Otawara's channel works from hand and needs {U},
    which only a basic Island still makes."""
    locked = report({**LANDS, "Thespian's Stage": 4}, "Breeding Pool", MOON, "Mountain")
    (moon,) = [lock for lock in locked["verdict"]["me"]["locks"] if lock["label"] == "Blood Moon"]
    assert "only make {R}" in moon["text"] and moon["outLines"] == [] and moon["outs"] == 0.0
    assert moon["wins"] == moon["assembled"]  # no out: every game it lands is theirs
    out = report({**LANDS, "Thespian's Stage": 4, "Otawara, Soaring City": 4, "Island": 4}, "Breeding Pool",
                 MOON, "Mountain")
    (moon,) = [lock for lock in out["verdict"]["me"]["locks"] if lock["label"] == "Blood Moon"]
    (otawara,) = [o for o in moon["outLines"] if o["out"] == "answer"]
    assert otawara["card"] == "Otawara, Soaring City" and otawara["label"].startswith("Island + Otawara")
    assert "{U}" in otawara["label"] and 0 < otawara["curve"][-1] < 1 and otawara["method"] == "exact"
    assert 0 < moon["wins"] < moon["assembled"]
