"""Infinite loops read from the Rule IR (`effect_graph.loops`) and their lines (`LineSearch.loop_lines`).

Cards come from the Engine IR fixture (`tests/fixtures/card_ir.json`), except Goblin Welder: the Engine
does not compile its oracle text yet, so `WELDER` is a hand-built stand-in in the shape of Goblin
Engineer's activated ability (tap itself; sacrifice target artifact, return target artifact card from my
graveyard). Replace it with the compiled card once the Engine handles it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.lethal import threat_of
from deepdeck_examples.effect_graph.lines import line_label, run_lines
from deepdeck_examples.effect_graph.loops import BATTLEFIELD, GRAVEYARD, Piece, find_loops
from deepdeck_examples.effect_graph.win import Push

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]

_SELF = {"kind": "controllerOf", "object": {"kind": "self"}}
WELDER: dict[str, Any] = {
    "name": "Goblin Welder", "typeLine": "Creature — Goblin Artificer", "manaCost": "{R}", "power": "1",
    "toughness": "1",
    "rules": [{
        "kind": "activatedAbility", "source": {"kind": "self"},
        "costs": [{"kind": "tap", "object": {"kind": "self"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"id": "targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "controller": _SELF,
                            "where": {"kind": "cardTypeContains", "value": "Artifact"}}},
            {"id": "targetCardOperand", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                            "zone": {"kind": "graveyard", "player": _SELF}}}]},
        "effects": [
            {"kind": "sacrificePermanent", "permanent": {"id": "targetPermanent", "kind": "chosenTarget"}},
            {"kind": "moveCards", "cards": {"id": "targetCardOperand", "kind": "chosenTargets"},
             "to": {"kind": "battlefield", "player": _SELF, "tapped": False}}],
    }],
}
"""Stand-in IR for Goblin Welder until the Engine compiles it (oracle_machine_failure today)."""


def card(name: str) -> dict[str, Any]:
    return WELDER if name == "Goblin Welder" else CARDS[name]


def loops_of(copies: dict[str, int]) -> list[Any]:
    return find_loops({n: card(n) for n in copies}, copies)


def test_splinter_twin_on_pestermite_makes_unbounded_hasty_attackers() -> None:
    [loop] = loops_of({"Splinter Twin": 4, "Pestermite": 4})
    assert set(loop.pieces) == {Piece("Pestermite", BATTLEFIELD), Piece("Splinter Twin", BATTLEFIELD)}
    assert loop.hosts == (("Splinter Twin", "Pestermite"),)
    assert loop.gain == Push(life=2.0) and loop.attack == 2.0
    # Pestermite taps for Twin's granted ability: no haste, so it was in play since the turn began.
    assert loop.sick == ("Pestermite",)


def test_kiki_jiki_has_haste_and_needs_no_setup() -> None:
    [loop] = loops_of({"Kiki-Jiki, Mirror Breaker": 1, "Zealous Conscripts": 2})
    assert loop.gain == Push(life=3.0) and loop.sick == ()


def test_welder_swaps_cam_and_extruder_for_two_damage_an_iteration() -> None:
    [loop] = loops_of({"Goblin Welder": 4, "Sewer-veillance Cam": 4, "Legion Extruder": 4})
    assert set(loop.pieces) == {Piece("Goblin Welder", BATTLEFIELD), Piece("Sewer-veillance Cam", BATTLEFIELD),
                                Piece("Legion Extruder", GRAVEYARD)}
    assert loop.gain == Push(life=2.0) and loop.attack == 0.0
    assert loop.sick == ("Goblin Welder",)
    assert len(loop.actions) == 2


def test_welder_and_two_cams_loop_without_gain_is_no_loop() -> None:
    assert loops_of({"Goblin Welder": 4, "Sewer-veillance Cam": 2}) == []


def test_engineer_pays_mana_every_iteration_so_it_is_not_free() -> None:
    assert loops_of({"Goblin Engineer": 4, "Sewer-veillance Cam": 4, "Legion Extruder": 4}) == []


# -- lines ---------------------------------------------------------------------------------------------------


def searched(counts: dict[str, int], filler: str, size: int = 60) -> Any:
    cards = [card(n) for n, k in counts.items() for _ in range(k)]
    cards += [CARDS[filler]] * (size - len(cards))
    graph = build_effect_graph(cards)
    return run_lines(graph, chains=chains(GraphIndex(graph)), samples=200, definitions=cards)


def test_twin_deck_has_a_loop_line_with_impact_one_that_kills_when_online() -> None:
    search, lines, _ = searched({"Splinter Twin": 4, "Pestermite": 4, "Deceiver Exarch": 4,
                                 "Volcanic Island": 20}, "Island")
    loops = [line for line in lines if line.family == "loop"]
    assert loops and all(line.impact == 1.0 for line in loops)
    twin = next(line for line in loops if set(line.goal) == {"Pestermite", "Splinter Twin"})
    phases = {g.label: g.phase for g in twin.groups}
    assert phases == {"Pestermite": "setup", "Splinter Twin": "deploy"}
    assert line_label(twin) == "Pestermite + Splinter Twin (loop)"
    threat = threat_of(search, twin)
    assert threat.kind == "kill" and threat.offset(targets=search.win) == 0


def test_welder_line_bins_the_extruder_with_goblin_engineer() -> None:
    _, lines, pruned = searched({"Goblin Welder": 4, "Sewer-veillance Cam": 4, "Legion Extruder": 4,
                                 "Goblin Engineer": 4, "Mountain": 12, "Volcanic Island": 10}, "Island")
    loop = next(line for line in lines + pruned if line.family == "loop")
    roles = {(g.role, g.label) for g in loop.groups}
    assert ("loopBinner", "Legion Extruder") in roles
    assert {a.card for g in loop.groups if g.role == "loopBinner" for a in g.alternatives} == {"Goblin Engineer"}


def test_a_deck_with_no_loop_has_no_loop_line() -> None:
    _, lines, pruned = searched({"Reality Smasher": 4, "Thought-Knot Seer": 4, "Eldrazi Temple": 4,
                                 "Ancient Tomb": 4}, "Wastes" if "Wastes" in CARDS else "Mountain")
    assert not [line for line in lines + pruned if line.family == "loop"]
