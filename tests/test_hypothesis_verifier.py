"""The hypothesis verifier on small hand-built nets: sound refutations, tight quantities, routes."""

from __future__ import annotations

import time
from typing import Any

from deepdeck_examples.effect_graph.hypothesis_verifier import (
    Hypothesis,
    Verifier,
    at_least,
    power_at_least,
    victory,
)
from deepdeck_examples.effect_graph.petri import (
    PetriNet,
    Transition,
    add_control_net,
    build_petri_net,
    const,
    initial_marking,
    phase_place,
    rules_net,
    sorcery_window,
)


def creature(name: str, power: int, toughness: int, *keywords: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness),
            "rules": [{"kind": "keywordAbility", "ability": {"kind": k}, "source": {"kind": "self"}} for k in keywords]}


def board(mine: dict[str, tuple[dict[str, Any], int]], theirs: dict[str, tuple[dict[str, Any], int]],
          life: int, lands: int = 0) -> tuple[PetriNet, dict[str, float]]:
    """A net of both creature lists (plus `lands` red mana sources of mine), my first main phase,
    these creatures untapped, the opponent at `life`."""
    net = build_petri_net([c for c, _ in mine.values()], [c for c, _ in theirs.values()] or [creature("X", 0, 1)])
    if lands:
        net.add(Transition("mana:me:Mountain", "mana", "me", inputs=[("bf:me:Mountain", const(1))],
                           outputs=[("tapped:me:Mountain", const(1)), ("mana:me", const(1)),
                                    ("mana:me:R", const(1))]))
    marking = initial_marking(net, active="me", step="main1", life=life)
    marking["bf:me:Mountain"] = lands
    for side, cards in (("me", mine), ("opponent", theirs)):
        for name, (_, count) in cards.items():
            marking[f"bf:{side}:{name}"] = count
            marking[f"creatures:{side}"] = marking.get(f"creatures:{side}", 0) + count
    return net, marking


def red_ability(net: PetriNet, name: str, outputs: list[tuple[str, float]], cost: int = 1,
                step: str | None = None) -> None:
    """An ability of mine paid with `cost` red mana, at any time or only in `step`."""
    net.add(Transition(f"activate:me:{name}", "activate", "me", card=name,
                       inputs=[("mana:me", const(cost)), ("mana:me:R", const(cost))],
                       reads=[(phase_place("me", step), const(1))] if step else [],
                       outputs=[(p, const(v)) for p, v in outputs]))


# -- temporary places --------------------------------------------------------------------------


def ritual_net(bomb_step: str) -> tuple[PetriNet, dict[str, float]]:
    """A land (R), a sorcery-speed ritual (R -> RRR) and a bomb (RRR: 3 damage) usable only in
    `bomb_step`."""
    net = rules_net(["me", "opponent"])
    net.add(Transition("mana:me:Mountain", "mana", "me", inputs=[("bf:me:Mountain", const(1))],
                       outputs=[("tapped:me:Mountain", const(1)), ("mana:me", const(1)), ("mana:me:R", const(1))]))
    net.add(Transition("cast:me:Ritual", "cast", "me", "Ritual",
                       inputs=[("hand:me:Ritual", const(1)), ("mana:me", const(1)), ("mana:me:R", const(1))],
                       reads=[(sorcery_window("me"), const(1))],
                       outputs=[("mana:me", const(3)), ("mana:me:R", const(3)), ("gy:me", const(1))]))
    red_ability(net, "Bomb", [("lifeLost:opponent", 3)], cost=3, step=bomb_step)
    add_control_net(net)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Mountain": 1, "hand:me:Ritual": 1, "hand:me": 1})
    return net, marking


def test_mana_made_in_one_step_is_spent_in_that_step() -> None:
    net, marking = ritual_net("main1")
    verdict = Verifier(net, marking).verify(Hypothesis((at_least("lifeLost:opponent", 3),)))
    assert verdict.feasible
    assert verdict.counts["main1"] == {"mana:me:Mountain": 1, "cast:me:Ritual": 1, "activate:me:Bomb": 1}


def test_mana_does_not_survive_the_end_of_its_step() -> None:
    """The pool empties between steps (the passes' resets): the ritual's mana cannot pay for an
    ability used at the end step, and one land alone is not enough there."""
    net, marking = ritual_net("end")
    verdict = Verifier(net, marking).verify(Hypothesis((at_least("lifeLost:opponent", 3),)))
    assert not verdict.feasible
    kinds = {f.kind for f in verdict.reason}
    assert "hypothesis" in kinds
    # with three lands the end step pays for itself
    marking["bf:me:Mountain"] = 3
    assert Verifier(net, marking).verify(Hypothesis((at_least("lifeLost:opponent", 3),))).feasible


def test_a_reason_is_a_rule_on_the_initial_counts() -> None:
    net, marking = ritual_net("end")
    marking["bf:me:Mountain"] = 2
    verdict = Verifier(net, marking).verify(Hypothesis((at_least("lifeLost:opponent", 3),)))
    assert not verdict.feasible
    rule = verdict.rule()
    assert rule["marking"] == {"bf:me:Mountain": 2.0}
    assert "lifeLost:opponent" in rule["empty"]
    assert rule["constraints"] and rule["context"]["phase:me:end"] == 0


# -- combat and blocks ---------------------------------------------------------------------------


def test_a_flying_route_is_refuted_by_a_flying_blocker() -> None:
    bird = creature("Bird", 2, 2, "flying")
    for theirs, feasible in (({}, True), ({"Bear": (creature("Bear", 2, 2), 1)}, True),
                             ({"Drake": (creature("Drake", 2, 2, "flying"), 1)}, False),
                             ({"Spider": (creature("Spider", 1, 3, "reach"), 1)}, False)):
        net, marking = board({"Bird": (bird, 1)}, theirs, life=2)
        verdict = Verifier(net, marking).verify(victory())
        assert verdict.feasible is feasible, theirs
        if not feasible:
            blocker = next(iter(theirs))
            assert {f.kind for f in verdict.reason} >= {"hypothesis", "block"}
            assert any(f.key == f"bf:opponent:{blocker}" for f in verdict.reason)
            assert any(b["refutes"] and b["block"] for b in verdict.blocks)


def test_trample_spills_over_one_capped_blocker() -> None:
    """One block group per attacker (the net's pair): of two bears only one blocks the wurm, the
    excess over its toughness (5 - 2 = 3) reaches the player."""
    wurm = creature("Wurm", 5, 5, "trample")
    net, marking = board({"Wurm": (wurm, 1)}, {"Bear": (creature("Bear", 2, 2), 2)}, life=20)
    verifier = Verifier(net, marking)
    three = verifier.verify(Hypothesis((at_least("lifeLost:opponent", 3),)))
    assert three.feasible
    assert three.tight[0].best == 3 and three.tight[0].tight
    assert any(not b["refutes"] and b["block"] == {"block:me:Wurm:opponent:Bear": 1} for b in three.blocks)
    assert not verifier.verify(Hypothesis((at_least("lifeLost:opponent", 4),))).feasible


def test_a_hypothesis_feasible_only_at_a_tight_quantity() -> None:
    """Three lands, a pump (+1/+0 for R): the wurm's power reaches 5 + 3 = 8 and no more."""
    net, marking = board({"Wurm": (creature("Wurm", 5, 5), 1)}, {}, life=20, lands=3)
    red_ability(net, "Pump", [("boostEot:me:Wurm", 1)])
    verifier = Verifier(net, marking)
    eight = verifier.verify(Hypothesis((power_at_least(net, "me", "Wurm", 8, "declareBlockers"),)))
    assert eight.feasible
    assert eight.tight[0].tight and eight.tight[0].best == 8 - 5  # the constraint's part above the base power
    assert sum(counts.get("activate:me:Pump", 0) for counts in eight.counts.values()) == 3
    nine = verifier.verify(Hypothesis((power_at_least(net, "me", "Wurm", 9, "declareBlockers"),)))
    assert not nine.feasible
    assert nine.rule()["marking"].get("bf:me:Mountain") == 3


def test_forbidding_a_landmark_makes_the_hypothesis_infeasible() -> None:
    net, marking = board({"Wurm": (creature("Wurm", 5, 5), 1)}, {}, life=7, lands=2)
    red_ability(net, "Pump", [("boostEot:me:Wurm", 1)])
    verifier = Verifier(net, marking)
    goal = victory()
    assert verifier.verify(goal).feasible
    without = verifier.verify(goal.without(["activate:me:Pump"]))
    assert not without.feasible
    assert any(f.kind == "forbid" and f.key == "activate:me:Pump" for f in without.reason)
    marks = verifier.landmarks(goal)
    assert {"activate:me:Pump", "attack:me:Wurm", "mana:me:Mountain", "claim:me"} <= set(marks)


def test_routes_to_victory_split_by_family() -> None:
    """A 2/2 flier and a 2-damage ability against 4 life: only the two together win."""
    net, marking = board({"Bird": (creature("Bird", 2, 2, "flying"), 1)}, {}, life=4, lands=1)
    red_ability(net, "Shock", [("lifeLost:opponent", 2)])
    verifier = Verifier(net, marking)
    results = {(route.loss, route.family): verdict.feasible for route, verdict in verifier.verify_routes()}
    assert results[("lose:opponent:life", "any")]
    assert not results[("lose:opponent:life", "combat")]
    assert not results[("lose:opponent:life", "activate")]
    assert not results[("lose:opponent:library", "any")]


def test_the_largest_test_net() -> None:
    """Four kinds on my side (trample, flying, menace), three blocker kinds, lands and a pump:
    every attack the blockers can meet is checked against the opponent's best block. All in, the
    pumped wurm tramples 4 over a wall, one bird and the brute get through: 9 and no more."""
    mine = {"Wurm": (creature("Wurm", 5, 5, "trample"), 1), "Bird": (creature("Bird", 2, 2, "flying"), 2),
            "Brute": (creature("Brute", 3, 3, "menace"), 1), "Bear": (creature("Bear", 2, 2), 2)}
    theirs = {"Wall": (creature("Wall", 0, 4), 2), "Drake": (creature("Drake", 2, 2, "flying"), 1),
              "Elf": (creature("Elf", 1, 1), 1)}
    for life, feasible in ((9, True), (10, False)):
        net, marking = board(mine, theirs, life=life, lands=3)
        red_ability(net, "Pump", [("boostEot:me:Wurm", 1)])
        started = time.perf_counter()
        verdict = Verifier(net, marking).verify(victory())
        assert verdict.feasible is feasible
        assert verdict.size["transitions"] > 20
        assert time.perf_counter() - started < 30.0
    assert len(verdict.blocks) == 36 and all(b["refutes"] for b in verdict.blocks)
