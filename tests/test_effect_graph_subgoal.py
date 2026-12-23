"""The subgoal planner (`subgoal.py`) and where its subgoals come from (`subgoal_sources.py`).

Invented cards only. One test per generator; the search toward a subgoal (owed choices, the
distance in actions); the proof search as the judge (a position that reaches the subgoal and does
not win is dropped); the switch, off by default.
"""

from __future__ import annotations

import itertools
import time
from collections import Counter
from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_effect_graph_combat_bound import (
    BEAR,
    BOAR,
    DEFENCE,
    DRAKE,
    LONER,
    OX,
    RAT,
    RHINO,
    ROGUE,
    SLAYER,
    SPIDER,
    TWIN,
    WALL,
    Board,
    creature,
    main1,
)
from test_effect_graph_petri_attack_restrictions import BIRD, SKY_WALL, TOLL
from test_effect_graph_petri_block_rules import BAIT, BLOCKER_DRAWS
from test_net_adversary import ME, THEM, Stub

from deepdeck_examples.effect_graph import netkernel, subgoal
from deepdeck_examples.effect_graph.adversarial import (
    INF,
    AdversarialResult,
    AndOrSearch,
    Holdings,
    Node,
)
from deepdeck_examples.effect_graph.components import SUBGOAL_PLANNERS
from deepdeck_examples.effect_graph.petri import (
    Guard,
    Least,
    Lin,
    PetriNet,
    Transition,
    build_petri_net,
    const,
    initial_marking,
    instant_window,
    sorcery_window,
    tokens,
)
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.subgoal import (
    BARREN,
    JUDGE_SHORT,
    UNPAID,
    Effort,
    SubgoalPlanner,
    SubgoalSearch,
    Turns,
    default_subgoal_planner,
)
from deepdeck_examples.effect_graph.subgoal_sources import (
    GENERATORS,
    IN_COMBAT,
    Subgoal,
    after_combat,
    falls_short,
    negated,
    propose,
)
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "target"}


def spell(name: str, effect: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": "{1}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": {
                "kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [effect]}]}


FIELD: dict[str, Any] = {"name": "Field", "typeLine": "Land", "rules": [
    {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
     "effects": [{"kind": "addMana", "mana": "{C}", "player": {"kind": "controllerOf", "object": SELF}}]}]}
SNARE = spell("Snare", {"kind": "tapPermanent", "permanent": TARGET})
RAIDER = creature("Raider", 2, 2)


def goals_of(net: PetriNet, marking: dict[str, float], primitive: str) -> list[Subgoal]:
    goals, abstained = propose(AndOrSearch(net, "me"), marking)
    assert not abstained
    return [g for g in goals if g.primitive == primitive]


def reached(goals: list[Subgoal], marking: dict[str, float], **places: float) -> bool:
    changed = {**marking, **{p.replace("__", ":"): v for p, v in places.items()}}
    return any(g.reached(changed) for g in goals)


# -- one generator per primitive --------------------------------------------------------------------


def test_unblocked_asks_for_the_power_missing() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {}, 7)
    goals = goals_of(net, marking, "unblocked")
    assert goals and not reached(goals, marking, boostEot__me__Ox=1)
    assert reached(goals, marking, boostEot__me__Ox=2)


def test_evasion_asks_for_the_few_creatures_that_can_block_to_be_gone() -> None:
    net, marking = main1({"Drake": (DRAKE, 1)}, {"Bear": (BEAR, 1), "Spider": (SPIDER, 1)}, 3)
    goals = goals_of(net, marking, "evasion")
    assert not reached(goals, marking, bf__opponent__Bear=0)
    assert reached(goals, marking, bf__opponent__Spider=0)


def test_menace_asks_for_one_blocker_left() -> None:
    net, marking = main1({"Rogue": (ROGUE, 1)}, {"Bear": (BEAR, 2)}, 4)
    assert reached(goals_of(net, marking, "menace"), marking, bf__opponent__Bear=1)


def test_single_block_counts_the_blockers_the_attack_can_face() -> None:
    net, marking = main1({"Ox": (OX, 3)}, {"Bear": (BEAR, 3)}, 10)
    goals = goals_of(net, marking, "single_block")  # two unblocked Oxen are lethal: one blocker at most
    assert not reached(goals, marking, bf__opponent__Bear=2)
    assert reached(goals, marking, bf__opponent__Bear=1)


def test_trample_asks_for_power_over_every_possible_blocker() -> None:
    net, marking = main1({"Rhino": (RHINO, 1)}, DEFENCE, 3)  # 7 power, 8 toughness in front
    goals = goals_of(net, marking, "trample")
    assert not reached(goals, marking, boostEot__me__Rhino=3)
    assert reached(goals, marking, boostEot__me__Rhino=4)
    assert reached(goals, marking, bf__opponent__Wall=0)  # or less toughness in front


def test_trample_with_one_blocker_at_most_asks_it_of_each_blocker_alone() -> None:
    net, marking = main1({"Loner": (LONER, 1)}, DEFENCE, 5)  # 3 over the Wall, 5 over a Bear
    goals = goals_of(net, marking, "trample")
    assert not reached(goals, marking, bf__opponent__Bear=0)
    assert reached(goals, marking, bf__opponent__Wall=0) and reached(goals, marking, boostEot__me__Loner=2)


def test_blocker_cap_asks_for_the_joins_to_close() -> None:
    net, marking = main1({"Rhino": (RHINO, 1)}, DEFENCE, 3)
    cap = Guard(net.place("ctr:me:Rhino", "rule", "me"), "<=", const(0))
    for t in net.transitions.values():
        if t.id.startswith("block:me:Rhino:") and t.id.endswith("#help"):
            t.guards.append(cap)
    goals = goals_of(net, marking, "blocker_cap")
    assert goals and not reached(goals, marking) and reached(goals, marking, ctr__me__Rhino=1)


def test_cant_block_asks_for_the_prohibition() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    ban = Guard(net.place("pacified:opponent:Wall", "rule", "opponent"), "<=", const(0), "prohibition")
    net.transitions["block:me:Ox:opponent:Wall"].guards.append(ban)
    goals = goals_of(net, marking, "cant_block")
    assert goals and reached(goals, marking, pacified__opponent__Wall=1)


def pacifiable(walls: int, life: int) -> tuple[PetriNet, dict[str, float]]:
    """An Ox against `walls` creatures, each of which a counter of its own forbids to block it."""
    names = ["Wall", "Bear", "Spider"][:walls]
    net, marking = main1({"Ox": (OX, 1)}, {n: ({"Wall": WALL, "Bear": BEAR, "Spider": SPIDER}[n], 1) for n in names}, life)
    for name in names:
        ban = Guard(net.place(f"pacified:opponent:{name}", "rule", "opponent"), "<=", const(0), "prohibition")
        net.transitions[f"block:me:Ox:opponent:{name}"].guards.append(ban)
    return net, marking


def test_cant_block_asks_together_for_what_no_prohibition_does_alone() -> None:
    net, marking = pacifiable(2, 5)
    goals = goals_of(net, marking, "cant_block")
    assert len(goals) == 1 and len(goals[0].conditions) == 2
    assert not reached(goals, marking, pacified__opponent__Wall=1)
    assert reached(goals, marking, pacified__opponent__Wall=1, pacified__opponent__Bear=1)
    net, marking = pacifiable(2, 6)  # not lethal even with every block forbidden
    assert goals_of(net, marking, "cant_block") == []


def test_a_choice_that_holds_every_move_is_no_prohibition_to_ask_for() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    asked = Guard(net.place("asked:me", "rule", "me"), "<=", const(0), "prohibition")
    for t in net.transitions.values():
        if t.kind in {"block", "pass"}:
            t.guards.append(asked)
    assert goals_of(net, marking, "cant_block") == []


def test_the_bound_tries_one_kind_of_attacker_alone() -> None:
    # a second creature may join the Rhino's block unless the Raider stays home
    net, marking = main1({"Rhino": (RHINO, 1), "Raider": (RAIDER, 1)}, DEFENCE, 3)
    home = Guard("ctr:me:Rhino", "<=", Lin(1e6, ((-1e6, "bf:me:Raider", False),), floor=-1e9))
    net.place("ctr:me:Rhino", "rule", "me")
    for t in net.transitions.values():
        if t.id.startswith("block:me:Rhino:") and t.id.endswith("#help"):
            t.guards.append(home)
    search = AndOrSearch(net, "me")
    assert falls_short(search, marking)  # no counter yet: they block the Rhino together
    assert not falls_short(search, {**marking, "ctr:me:Rhino": 1.0})  # 7 over the Wall's 4, alone


def test_the_opposite_of_a_guard() -> None:
    for op in ("<=", ">="):
        guard = Guard("p", op, const(2))
        opposite = negated(guard)
        assert opposite is not None
        assert all(guard.holds({"p": n}) != opposite.holds({"p": n}) for n in range(6))


def test_a_double_striker_needs_half_the_power_missing() -> None:
    net, marking = main1({"Twin": (TWIN, 1)}, {}, 6)
    goals = goals_of(net, marking, "unblocked")
    assert not reached(goals, marking) and reached(goals, marking, boostEot__me__Twin=1)


def test_trample_counts_what_the_blocks_own_trigger_adds() -> None:
    alone = {**BOAR, "rules": [*BOAR["rules"], *creature("", 0, 0, "maxOneBlocker")["rules"]]}
    net, marking = main1({"Boar": (alone, 1)}, {"Wall": (WALL, 1)}, 3)
    goals = goals_of(net, marking, "trample")  # 4 + 2 when blocked, over 4: one more
    assert goals and not reached(goals, marking) and reached(goals, marking, boostEot__me__Boar=1)


def test_trample_over_a_first_striker_that_kills_it_asks_for_it_to_be_gone() -> None:
    net, marking = main1({"Loner": (LONER, 1)}, {"Slayer": (SLAYER, 1)}, 6)
    goals = goals_of(net, marking, "trample")
    assert goals and not reached(goals, marking, boostEot__me__Loner=9)
    assert reached(goals, marking, bf__opponent__Slayer=0)


def test_no_subgoal_where_the_bound_abstains_or_the_attack_is_lethal() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, 5)
    net.transitions["hit:me:Ox:combatDamage"].outputs.append(("poison:opponent", const(1)))  # both totals at once
    goals, abstained = propose(AndOrSearch(net, "me"), marking)
    assert goals == [] and abstained == {"mixed": 1}
    net, marking = main1({"Ox": (OX, 1)}, {}, 5)
    assert propose(AndOrSearch(net, "me"), marking) == ([], {})
    assert set(GENERATORS) == {"unblocked", "evasion", "menace", "single_block", "trample", "blocker_cap", "cant_block",
                               "kept_home", "direct_damage", "empty_library"}


def test_an_effect_on_top_of_the_combat_leaves_an_estimate() -> None:
    # a blocker with lifelink after a first striker: no bound to gate a proof with, but the attack
    # still lacks damage to be lethal
    medic = creature("Medic", 2, 2, "lifelink")
    net, marking = main1({"Lancer": (creature("Lancer", 5, 5, "firstStrike"), 1)}, {"Medic": (medic, 1)}, 6)
    search, estimated = AndOrSearch(net, "me"), Counter[str]()
    goals, abstained = propose(search, marking, estimated)
    assert goals and not abstained and estimated == {"lifelink": 1}
    assert not falls_short(search, marking)  # an estimate never cuts the judge's look at a position


def test_blockers_that_must_all_block_one_attacker_make_the_others_lethal() -> None:
    # both Bears have to block the Bait: the Ox alone is lethal, whatever they declare
    net, marking = main1({"Bait": (BAIT, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 2)}, 5)
    search = AndOrSearch(net, "me")
    assert propose(search, marking) == ([], {}) and not falls_short(search, marking)
    assert falls_short(search, {**marking, "startLife:opponent": 6.0})
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.verified is True


def test_the_life_a_blocker_gains_counts_against_the_attack() -> None:
    # one Ox blocked by the Medic, the other deals 5 and the Medic gives 2 back
    medic = creature("Medic", 2, 2, "lifelink")
    net, marking = main1({"Ox": (OX, 2)}, {"Medic": (medic, 1)}, 5)
    search = AndOrSearch(net, "me")
    assert falls_short(search, marking) and not falls_short(search, {**marking, "startLife:opponent": 3.0})
    goals = goals_of(net, marking, "single_block")
    assert not reached(goals, marking) and reached(goals, marking, bf__opponent__Medic=0)
    # a trampler: 3 over the Medic less the 2 it gives back, 4 missing of 5
    net, marking = main1({"Loner": (creature("Loner", 5, 5, "trample", "maxOneBlocker"), 1)}, {"Medic": (medic, 1)}, 5)
    goals = goals_of(net, marking, "trample")
    assert not reached(goals, marking, boostEot__me__Loner=3) and reached(goals, marking, boostEot__me__Loner=4)


def pings(net: PetriNet, marking: dict[str, float], fuel: int) -> dict[str, float]:
    """An ability of my first main phase that takes 2 life, `fuel` times."""
    net.add(Transition("ping", "activate", "me", inputs=[("fuel:me", const(1))], reads=[("phase:me:main1", const(1))],
                       outputs=[("lifeLost:opponent", const(2))]))
    return {**marking, "fuel:me": float(fuel)}


def test_life_lost_outside_combat_counts_with_the_attack() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {}, 9)
    assert goals_of(net, marking, "direct_damage") == []  # nothing takes life before combat
    marking = pings(net, marking, 2)
    direct = goals_of(net, marking, "direct_damage")
    assert [reached([g], marking, lifeLost__opponent=n) for n in (3, 4, 8, 9) for g in direct] == \
        [False, False, True, False, True, False, True, True]  # the 5 of the Ox, or all 9
    alone = goals_of(net, marking, "unblocked")  # 4 more, whichever way
    assert not reached(alone, marking, boostEot__me__Ox=2) and not reached(alone, marking, lifeLost__opponent=2)
    assert reached(alone, marking, boostEot__me__Ox=2, lifeLost__opponent=2)
    distance = SubgoalSearch(net).distance(direct[0])
    assert distance(marking) == 2.0 and distance({**marking, "lifeLost:opponent": 2.0, "fuel:me": 1.0}) == 1.0


def test_the_planner_wins_with_no_attack_at_all() -> None:
    net, marking = main1({}, {"Wall": (WALL, 1)}, 4)
    marking = pings(net, marking, 2)
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.status == "proven" and result.verified is True
    assert planner.counts["proven.direct_damage"] == 1
    assert [s.transition for steps, side in result.line if side == "me" for s in steps] == ["ping", "ping"]
    assert planner.plan({**marking, "startLife:opponent": 5.0}, max_seconds=60) is None


def taint(net: PetriNet, marking: dict[str, float], fuel: int) -> dict[str, float]:
    """An ability of my first main phase that adds one poison counter where there is one, `fuel` times."""
    net.add(Transition("taint", "activate", "me", inputs=[("fuel:me", const(1))], reads=[("phase:me:main1", const(1))],
                       outputs=[("poison:opponent", Least(const(1), tokens("poison:opponent")))]))
    return {**marking, "fuel:me": float(fuel)}


def test_an_infect_attack_asks_for_the_poison_missing() -> None:
    net, marking = main1({"Rat": (RAT, 1), "Ox": (OX, 1)}, {}, 20)
    marking["poison:opponent"] = 7.0
    search = AndOrSearch(net, "me")
    assert falls_short(search, marking) and not falls_short(search, {**marking, "poison:opponent": 8.0})
    goals = goals_of(net, marking, "unblocked")
    assert reached(goals, marking, boostEot__me__Rat=1)  # 3 counters, whatever the life left
    assert not reached(goals, marking, boostEot__me__Ox=14) and reached(goals, marking, boostEot__me__Ox=15)


def test_poison_given_outside_combat_counts_with_infect() -> None:
    net, marking = main1({"Rat": (RAT, 1)}, {}, 20)
    marking = taint(net, marking, 3)
    assert goals_of(net, marking, "direct_damage") == []  # nothing to add to yet
    marking["poison:opponent"] = 6.0
    direct = goals_of(net, marking, "direct_damage")
    assert [reached([g], marking, poison__opponent=n) for n in (7, 8, 9, 10) for g in direct] == \
        [False, False, True, False, True, False, True, True]  # the 2 of the Rat, or all 10
    assert SubgoalSearch(net).distance(direct[0])(marking) == 2.0  # one counter at a time
    alone = goals_of(net, marking, "unblocked")
    assert not reached(alone, marking, boostEot__me__Rat=1)
    assert reached(alone, marking, boostEot__me__Rat=1, poison__opponent=7)


def test_the_planner_wins_by_poison() -> None:
    net, marking = main1({"Rat": (RAT, 1)}, {}, 20)
    marking = {**taint(net, marking, 1), "poison:opponent": 7.0}
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.status == "proven" and result.verified is True
    assert not any(k.startswith("abstained") for k in planner.counts)
    assert "taint" in [s.transition for steps, side in result.line if side == "me" for s in steps]


def ability(net: PetriNet, name: str, outputs: list[tuple[str, Any]], *, during: str | None = None,
            inputs: tuple[tuple[str, Any], ...] = ()) -> None:
    """An ability of mine that spends one `fuel:me`, in a main phase or in the step `during`."""
    window = sorcery_window("me") if during is None else f"phase:me:{during}"
    net.add(Transition(name, "activate", "me", inputs=[("fuel:me", const(1)), *inputs], reads=[(window, const(1))],
                       outputs=outputs))


def shelf(marking: dict[str, float], cards: int, fuel: int) -> dict[str, float]:
    return {**marking, "lib:opponent": float(cards), "libSize:opponent": float(cards), "fuel:me": float(fuel)}


LURE = {**BAIT, "name": "Lure", "rules": [*BAIT["rules"], BLOCKER_DRAWS]}
"""All creatures able to block it do; each one that does draws its controller a card."""


def lured(cards: int, fuel: int = 0) -> tuple[PetriNet, dict[str, float]]:
    """The Lure and a flier whose hit mills three, against two Bears and a library of `cards`."""
    net, marking = main1({"Lure": (LURE, 1), "Drake": (DRAKE, 1)}, {"Bear": (BEAR, 2)}, 40)
    net.place("trig:me:Drake:mill", "event", "me")
    net.transitions["hit:me:Drake:combatDamage"].outputs.append(("trig:me:Drake:mill", const(1)))
    mill = Least(const(3), tokens("lib:opponent"))
    net.add(Transition("mill", "trigger", "me", inputs=[("trig:me:Drake:mill", const(1)), ("lib:opponent", mill)],
                       outputs=[("libOut:opponent", mill)], urgent=True))
    return net, shelf(marking, cards, fuel)


def test_the_planner_wins_by_a_draw_from_an_empty_library() -> None:
    net, marking = main1({}, {"Wall": (WALL, 1)}, 20)
    ability(net, "cram", [("drawReq:opponent", const(2))])
    search = AndOrSearch(net, "me")
    assert goals_of(net, shelf(marking, 4, 2), "empty_library") == []  # four draws from four cards
    marking = shelf(marking, 3, 2)
    goals = [g for g in propose(search, marking)[0] if g.primitive == "empty_library"]
    assert reached(goals, marking, drawReq__opponent=4) and not reached(goals[-1:], marking, drawReq__opponent=1)
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.status == "proven" and result.verified is True
    # the two cards the first one asks for are drawn before the second one is used
    mine = [s.transition.split(":")[0] for steps, side in result.line if side == "me" for s in steps]
    assert mine[:4] == ["cram", "draw", "draw", "cram"]


def test_a_planned_move_never_comes_before_a_draw_that_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = main1({}, {"Wall": (WALL, 1)}, 20)
    ability(net, "slow", [("lifeLost:opponent", const(1))])
    net.add(Transition("quick", "activate", "me", inputs=[("fuel:me", const(1))], reads=[(instant_window("me"), const(1))],
                       outputs=[("lifeLost:opponent", const(1))]))
    marking = shelf(marking, 5, 2)
    waiting = {**marking, "drawReq:opponent": 1.0}

    def allowed(at: dict[str, float]) -> list[str]:
        judge = AndOrSearch(net, "me")
        return [name for name in ("slow", "quick") if judge.planned_child(Node(at, mine=True), (Step(name),)) is not None]

    assert allowed(marking) == ["slow", "quick"] and allowed(waiting) == []
    judge = AndOrSearch(net, "me")
    assert subgoal._follow(judge, Node(waiting, mine=True), [(Step("slow"),)], frozenset()) is None
    # the draw first, then the move, from each card the draw may bring
    planned = SubgoalSearch(net).children(waiting, Subgoal("test", "a life lost", (Guard("lifeLost:opponent", ">=", const(1)),)))
    assert planned and all(net.transitions[moves[0][-1].transition].kind == "draw" for moves, _ in planned)
    ends = subgoal._follow(judge, Node(waiting, mine=True), planned[0][0], frozenset())
    assert ends is not None and len(ends) > 1
    assert all(end.marking["lifeLost:opponent"] == 1 and not end.marking.get("drawReq:opponent") for end in ends)
    # with priority held, only what is legal at instant speed
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    assert allowed(waiting) == ["quick"]


def test_a_planned_move_gets_the_judges_answers_and_waits_for_an_owed_choice() -> None:
    net, marking = main1({"Bear": (BEAR, 1)}, {"Wall": (WALL, 1)}, 20)
    ability(net, "cram", [("drawReq:opponent", const(1))])
    marking = shelf(marking, 5, 1)
    judge = AndOrSearch(net, "me")
    assert judge.planned_child(Node(marking, mine=True), (Step("cram"),)) is not None
    judge._owed_places = ["owed:opponent"]
    assert judge.planned_child(Node({**marking, "owed:opponent": 1.0}, mine=True), (Step("cram"),)) is None
    judge.ban({"cram"})
    assert judge.planned_child(Node(marking, mine=True), (Step("cram"),)) is None
    # a pass out of the declaration of attackers opens the opponent's blocks
    at = net.settle(marking)
    for step in ("pass:me:main1", "pass:me:beginCombat", "attack:me:Bear"):
        at = net.settle(net.fire(at, step))
    child = judge.planned_child(Node(at, mine=True), (Step("pass:me:declareAttackers"),))
    assert child is not None and child.blocks_ok and not child.mine


def test_a_mill_empties_the_library_and_wins_nothing_without_a_draw() -> None:
    net, marking = main1({}, {"Wall": (WALL, 1)}, 20)
    mill = Least(const(3), tokens("lib:opponent"))
    ability(net, "grind", [("libOut:opponent", mill)], inputs=(("lib:opponent", mill),))
    assert goals_of(net, shelf(marking, 3, 2), "empty_library") == []
    ability(net, "cram", [("drawReq:opponent", const(1))])
    assert goals_of(net, shelf(marking, 3, 2), "empty_library")


def test_each_source_of_the_library_total_counts_once() -> None:
    net, marking = lured(6, 1)
    ability(net, "cram", [("drawReq:opponent", const(2))])
    ability(net, "cram again", [("drawReq:opponent", const(2))])  # the same fuel: one source
    library = AndOrSearch(net, "me")._combat_model().library
    assert library.block == (1.0, 1.0) and library.hits["atk:me:Drake"] == (3.0, 0.0)
    assert library.most(marking) == (7.0, 4.0)  # two blockers, one hit, one ability
    assert library.possible(marking) and not library.possible(shelf(marking, 7, 1))
    assert not library.possible(shelf(marking, 5, 0)) and library.possible(shelf(marking, 4, 0))


def test_the_attack_is_chosen_by_the_library_it_leaves() -> None:
    net, marking = lured(6, 1)
    ability(net, "cram", [("drawReq:opponent", const(2))])
    # two draws for the blocks, three cards milled: one card and the draw after it are left, far
    # nearer than the life
    assert after_combat(AndOrSearch(net, "me"), marking) == (1, 2.0)


def test_a_move_after_the_blocks_adds_to_what_a_kept_card_takes(monkeypatch: pytest.MonkeyPatch) -> None:
    # two draws for the blocks, three cards milled; the purge draws one per card on the pile, which only the
    # declare-blockers step can fill
    net, marking = lured(6, 3)
    ability(net, "recall", [("pile:opponent", const(1))], during="declareBlockers")
    pile = Least(const(4), tokens("pile:opponent"))
    ability(net, "purge", [("drawReq:opponent", pile)], inputs=(("pile:opponent", pile),))
    combat = net.settle(net.fire(marking, "pass:me:main1"))
    monkeypatch.setattr(subgoal, "JUDGE_NODES", 1)  # the blocks are not proven at a glance
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    assert planner._by_cases(combat, float("inf")) and planner.counts["proven.after_blocks"] == 1
    monkeypatch.setattr(SubgoalPlanner, "_after_blocks", lambda *_: None)
    assert not SubgoalPlanner(AndOrSearch(net, "me"))._by_cases(combat, float("inf"))


def test_a_line_that_kills_me_first_reaches_nothing() -> None:
    # an ability that takes one life from each player, me at 2 and the opponent at 3: twice would leave
    # it the one life my attack takes, but I am dead by then
    net, marking = main1({"Pup": (creature("Pup", 1, 1), 1)}, {}, 3)
    net.add(Transition("plague", "activate", "me", inputs=[("fuel:me", const(1))], reads=[("phase:me:main1", const(1))],
                       outputs=[("lifeLost:opponent", const(1)), ("lifeLost:me", const(1))]))
    marking = {**marking, "fuel:me": 4.0, "startLife:me": 2.0}
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    assert planner.plan(marking, max_seconds=60) is None
    assert planner.counts["lost"] >= 1 and planner.counts["reached"] == planner.counts["rejected"] == 0
    result = planner.plan({**marking, "startLife:me": 4.0}, max_seconds=60)
    assert result is not None and result.verified is True and planner.counts["hopeless"] == 0


def test_an_attack_tax_is_paid_for_the_attackers_that_deal_the_most() -> None:
    mine: Board = {"Ox": (OX, 1), "Pup": (creature("Pup", 1, 1), 1), "Field": (FIELD, 1)}
    net, marking = main1(mine, {"Toll": (TOLL, 1)}, 6)
    search, estimated = AndOrSearch(net, "me"), Counter[str]()
    position = search._blocks_position(marking)
    assert position is not None and position["atk:me:Ox"] == 1 and not position.get("atk:me:Pup")
    goals, _ = propose(search, marking, estimated)
    assert estimated == {"attackTax": 1} and not falls_short(search, marking)  # not surely the best attack
    home = [g for g in goals if g.primitive == "kept_home"]  # both attack for 6
    assert home and reached(home, marking, bf__me__Field=2) and reached(home, marking, bf__opponent__Toll=0)
    assert propose(search, {**marking, "bf:me:Field": 2.0}) == ([], {})


def test_a_condition_on_the_attack_keeps_the_mana_it_costs() -> None:
    net, marking = main1({"Ox": (OX, 1), "Field": (FIELD, 1)}, {"Toll": (TOLL, 1)}, 7)
    goals = goals_of(net, marking, "unblocked")
    assert reached(goals, marking, boostEot__me__Ox=2)
    assert not reached(goals, marking, boostEot__me__Ox=2, bf__me__Field=0)


def test_the_planner_pays_the_tax_and_attacks() -> None:
    net, marking = main1({"Ox": (OX, 1), "Field": (FIELD, 1)}, {"Toll": (TOLL, 1)}, 5)
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.verified is True
    assert "attack:me:Ox" in [s.transition for steps, side in result.line if side == "me" for s in steps]


def test_a_creature_that_may_not_attack_is_worth_asking_for() -> None:
    net, marking = main1({"Bird": (BIRD, 1)}, {"Sky Wall": (SKY_WALL, 1)}, 1)
    marking["prohibit:attack:me:Sky Wall"] = 1
    goals = goals_of(net, marking, "kept_home")
    assert goals and not reached(goals, marking)
    assert reached(goals, {**marking, "prohibit:attack:me:Sky Wall": 0.0})
    assert goals_of(net, {**marking, "startLife:opponent": 2.0}, "kept_home") == []  # not lethal with it


# -- how do I reach X -----------------------------------------------------------------------------


def snares(life: int = 6) -> tuple[PetriNet, dict[str, float]]:
    """Four 2/2s against four creatures, the opponent at 6, three Snares (tap a creature) and
    five lands: with one blocker left, three Raiders are lethal."""
    theirs = [creature("Guard", 1, 1), creature("Hound", 2, 2), WALL, creature("Giant", 4, 6)]
    net = build_petri_net([RAIDER, FIELD, SNARE], theirs)
    marking = initial_marking(net, active="me", step="main1", life=life)
    marking.update({"bf:me:Raider": 4, "creatures:me": 4, "bf:me:Field": 5, "lands:me": 5, "perms:me": 9,
                    "hand:me:Snare": 3, "hand:me": 3, "creatures:opponent": 4, "perms:opponent": 4})
    marking.update({f"bf:opponent:{c['name']}": 1 for c in theirs})
    return net, net.settle(marking)


def crowd() -> tuple[PetriNet, dict[str, float]]:
    """Four 2/2s against six creatures, the opponent at 6. Five of my cards each remove a blocker
    their own way, which leaves one; two pumps and a creature waste the mana."""
    theirs = [creature("Guard", 1, 1), creature("Hound", 2, 2), WALL, creature("Sentry", 1, 4),
              creature("Giant", 4, 6), creature("Scout", 1, 2)]
    zap = spell("Zap", {"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}, "recipient": TARGET,
                        "source": SELF})
    gust = spell("Gust", {"kind": "returnToOwnersHand", "object": TARGET})
    growth = spell("Growth", {"kind": "modifyPowerToughness", "object": TARGET,
                              "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2},
                              "duration": {"kind": "untilEndOfCurrentTurn"}})
    net = build_petri_net([RAIDER, creature("Calf", 1, 3), FIELD, SNARE, zap, gust, growth], theirs)
    marking = initial_marking(net, active="me", step="main1", life=6)
    hand = {"Snare": 3, "Zap": 1, "Gust": 1, "Growth": 2, "Calf": 1}
    marking.update({f"hand:me:{name}": n for name, n in hand.items()})
    marking.update({"hand:me": 8, "bf:me:Raider": 4, "creatures:me": 4, "bf:me:Field": 7, "lands:me": 7,
                    "perms:me": 11, "creatures:opponent": 6, "perms:opponent": 6})
    marking.update({f"bf:opponent:{c['name']}": 1 for c in theirs})
    return net, net.settle(marking)


def test_the_planner_proves_in_a_few_nodes_what_the_search_does_not() -> None:
    net, marking = crowd()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_nodes=200, max_seconds=60)
    assert result is not None and result.status == "proven" and result.verified is True
    counts = planner.counts
    assert counts["proposed.single_block"] == 1 and counts["proven"] == 1
    spent = counts["nodes"] + counts["judgeNodes"]
    # the line starts at the root: five blockers removed, then the attack
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert sum(t.startswith("cast:me:") for t in mine) == 5 and "attack:me:Raider" in mine
    plain = AndOrSearch(net, "me").prove(marking, max_nodes=10 * spent, max_seconds=60)
    assert plain.status == "budget", (spent, plain.nodes)  # ten times the nodes are not enough from the root


@pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")
def test_the_planner_runs_on_the_kernel_with_the_same_result(monkeypatch: pytest.MonkeyPatch) -> None:
    counts = []
    for on in (False, True):
        monkeypatch.setattr(netkernel, "ENABLED", on)
        net, marking = snares()
        planner = SubgoalPlanner(AndOrSearch(net, "me"))
        assert (net.kernel is not None) is on
        assert planner.plan(marking, max_nodes=200, max_seconds=60) is not None
        counts.append((planner.counts["nodes"], planner.counts["judgeNodes"]))
    assert counts[0] == counts[1]


def test_a_removal_is_one_action_and_a_shared_lever_counts_once() -> None:
    net, marking = main1({"Loner": (LONER, 1)}, DEFENCE, 7)
    net.add(Transition("surge", "activate", "me", inputs=[("fuel:me", const(1))],
                       outputs=[("boostEot:me:Loner", const(4))]))
    net.add(Transition("banish", "activate", "me", inputs=[("salt:me", const(1)), ("bf:opponent:Wall", const(1))]))
    goal = goals_of(net, marking, "trample")[0]
    distance = SubgoalSearch(net).distance(goal)
    marking.update({"fuel:me": 1, "salt:me": 1})
    # 4 more power answers the Bears and the Wall at once: one action, not one per blocker
    assert distance(marking) == 1.0
    assert distance({**marking, "boostEot:me:Loner": 4}) == 0.0
    assert distance({**marking, "boostEot:me:Loner": 2, "fuel:me": 0}) == 1.0  # only the Wall is left: remove it


def test_a_subgoal_nothing_in_the_net_can_move_is_dropped() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {"Bear": (BEAR, 1)}, 5)
    goal = Subgoal("test", "a place no transition writes", (Guard("moon:me", ">=", const(1)),))
    assert SubgoalSearch(net).distance(goal)(marking) == INF
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    assert planner.plan(marking, goals=[goal]) is None
    assert planner.counts["unreachable"] == 1 and planner.counts["nodes"] == 0


def owed() -> tuple[PetriNet, dict[str, float]]:
    """An Ox against a Wall, the opponent at 5: calling the herald leaves a trigger that must
    choose what it taps."""
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    net.add(Transition("call", "activate", "me", card="Herald", label="call", inputs=[("fuel:me", const(1))],
                       reads=[(sorcery_window("me"), const(1))], outputs=[("trig:me:Herald:0", const(1))]))
    for side, kind in (("me", "Ox"), ("opponent", "Wall")):
        net.add(Transition(f"trigger:me:Herald:0@{kind}", "trigger", "me", card="Herald", label=f"tap {kind}",
                           inputs=[("trig:me:Herald:0", const(1)), (f"bf:{side}:{kind}", const(1))],
                           outputs=[(f"tapped:{side}:{kind}", const(1))]))
    return net, {**marking, "fuel:me": 1.0}


def test_an_action_and_the_choice_it_leaves_owing_are_one_move() -> None:
    net, marking = owed()
    search = SubgoalSearch(net)
    goal = goals_of(net, marking, "single_block")[0]
    children = search.children(marking, goal)
    assert [[s.transition for move in moves for s in move] for moves, _ in children] == \
        [["call", "trigger:me:Herald:0@Ox"], ["call", "trigger:me:Herald:0@Wall"]]
    assert not any(child.get("trig:me:Herald:0") for _, child in children)  # never half an action
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.verified is True and planner.counts["nodes"] == 1
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert mine[:2] == ["call", "trigger:me:Herald:0@Wall"]


def test_where_an_equipment_goes_is_a_choice_an_action_leaves_owing() -> None:
    # `attach` is no choice for `Mover` (it is among the moves a turn makes): it must not be lost
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    asked = Guard(net.place("asked:me", "rule", "me"), "<=", const(0), "prohibition")
    for t in net.transitions.values():
        if not t.urgent:
            t.guards.append(asked)
    net.add(Transition("call", "activate", "me", inputs=[("fuel:me", const(1))], guards=[asked],
                       outputs=[("asked:me", const(1))]))
    for where in ("Ox", "stays"):
        net.add(Transition(f"attach:{where}", "attach", "me", inputs=[("asked:me", const(1))],
                           outputs=[(f"on:me:{where}", const(1))]))
    search = SubgoalSearch(net)
    goal = Subgoal("test", "it is on the Ox", (Guard("on:me:Ox", ">=", const(1)),))
    marking["fuel:me"] = 1.0
    assert [[s.transition for move in moves for s in move] for moves, _ in search.children(marking, goal)] == \
        [["call", "attach:Ox"], ["call", "attach:stays"]]
    found = [r for r in search.reach(marking, goal) if r is not None]
    assert [[s.transition for move in r.moves for s in move] for r in found] == [["call", "attach:Ox"]]


def test_the_work_goes_to_the_subgoal_the_search_comes_nearer_to() -> None:
    assert Effort(2.0, 1000).due() < Effort(5.0, 100).due()
    assert Effort(3.0, 10).due() < Effort(3.0, 11).due()  # equally near: in turns
    assert Effort(2.0, 10**6).due() > Effort(5.0, 100).due()  # and none waits for ever
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    for i in range(4):  # four ways to get nowhere, and a road of four steps to an open door
        net.add(Transition(f"idle{i}", "activate", "me", inputs=[(f"spare{i}:me", const(1))], outputs=[(f"done{i}:me", const(1))]))
        marking[f"spare{i}:me"] = 6.0
    net.add(Transition("step", "activate", "me", inputs=[("road:me", const(1))], outputs=[("walked:me", const(1))]))
    net.add(Transition("never", "activate", "me", inputs=[("moon:me", const(1))], outputs=[("far:me", const(1))]))
    net.add(Transition("moonrise", "activate", "me", inputs=[("sun:me", const(1))], outputs=[("moon:me", const(1))]))
    marking["road:me"] = 4.0
    far = [Subgoal("test", f"far {n}", (Guard("far:me", ">=", const(n)),)) for n in (4, 5, 6)]
    near = Subgoal("test", "walked", (Guard("walked:me", ">=", const(4)),))
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    planner.plan(marking, max_nodes=10, max_seconds=60, goals=[*far, near])
    assert planner.counts["reached"] >= 1  # in equal turns, four subgoals at four steps would take 16


def test_a_loop_that_may_go_on_is_finished_up_once_the_subgoal_holds() -> None:
    # the echo may tap the Wall, hum on for ever, or stop; the call stays on the stack until let go
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    kept = Guard(net.place("kept:me", "rule", "me"), "<=", const(0), "order")
    for t in net.transitions.values():
        if t.kind == "pass":
            t.guards.append(kept)
    net.add(Transition("call", "activate", "me", inputs=[("fuel:me", const(1))],
                       outputs=[("trig:me:Echo:0", const(1)), ("kept:me", const(1))]))
    net.add(Transition("release", "activate", "me", inputs=[("kept:me", const(1))], outputs=[("spent:me", const(1))]))
    wall = [("bf:opponent:Wall", const(1))], [("tapped:opponent:Wall", const(1)), ("trig:me:Echo:0", const(1))]
    for name, inputs, outputs in (("tap", *wall), ("hum", [], [("hum:me", const(1)), ("trig:me:Echo:0", const(1))]),
                                  ("stop", [], [])):
        net.add(Transition(f"trigger:me:Echo:0@{name}", "trigger", "me", card="Echo", label=name,
                           inputs=[("trig:me:Echo:0", const(1)), *inputs], outputs=outputs))
    marking["fuel:me"] = 1.0
    search = SubgoalSearch(net)
    goal = goals_of(net, marking, "single_block")[0]
    found = [r for r in itertools.islice(search.reach(marking, goal), 4) if r is not None]
    assert found and goal.reached(found[0].marking) and not search.unfinished(found[0].marking)
    assert [s.transition for move in found[0].moves for s in move][-2:] == ["trigger:me:Echo:0@stop", "release"]
    assert search.unfinished(found[1].marking) == {"trig:me:Echo:0", "kept:me"}  # then as it was reached


# -- attack first, finish after combat ---------------------------------------------------------------


def smite(damage: int = 2, life: int = 2, *, face: bool = True) -> tuple[PetriNet, dict[str, float]]:
    """Two 2/2s against one Wall, the opponent at `life` more than one of them deals: an attack takes
    2 whatever it blocks, and an ability of mine deals `damage` to it, in a main phase."""
    net, marking = main1({"Raider": (RAIDER, 2)}, {"Wall": (WALL, 1)}, 2 + life)
    net.add(Transition("smite", "activate", "me", inputs=[("fuel:me", const(1))],
                       reads=[(sorcery_window("me"), const(1))],
                       outputs=[("lifeLost:opponent" if face else "spent:me", const(damage))]))
    return net, {**marking, "fuel:me": 1.0}


def test_after_combat_counts_what_my_cards_left_still_have_to_do() -> None:
    net, marking = smite()
    assert after_combat(AndOrSearch(net, "me"), marking) == (1, 2.0)
    assert after_combat(AndOrSearch(net, "me"), {**marking, "fuel:me": 0.0}) is None  # next turn at best
    net, marking = main1({"Ox": (OX, 1)}, {}, 5)
    assert after_combat(AndOrSearch(net, "me"), marking) == (0, 0.0)
    net, marking = main1({}, {"Bear": (BEAR, 1)}, 5)
    assert after_combat(AndOrSearch(net, "me"), marking) is None  # no attack to read


def test_the_planner_attacks_first_and_finishes_after_combat() -> None:
    net, marking = smite()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.status == "proven" and result.verified is True
    assert planner.counts["proven.after_combat"] == 1
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert mine[0] == "pass:me:main1" and "attack:me:Raider" in mine  # nothing cast before the attack
    # the ability is what wins once the Wall blocks: without it there is no line
    assert SubgoalPlanner(AndOrSearch(net, "me")).plan({**marking, "fuel:me": 0.0}, max_seconds=60) is None


def test_a_finish_before_the_damage_is_is_valued_too() -> None:
    # the ability works only once blocks are declared: over by the end of combat
    net, marking = main1({"Raider": (RAIDER, 2)}, {"Wall": (WALL, 1)}, 4)
    net.add(Transition("ambush", "activate", "me", inputs=[("fuel:me", const(1))],
                       reads=[("phase:me:declareBlockers", const(1))], outputs=[("lifeLost:opponent", const(2))]))
    search = AndOrSearch(net, "me")
    assert after_combat(search, marking) is None  # no fuel, no finish
    marking["fuel:me"] = 1.0
    assert after_combat(search, marking) == (1 + IN_COMBAT, 2.0)
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.verified is True and planner.counts["proven.after_combat"] == 1


def siege() -> tuple[PetriNet, dict[str, float]]:
    """Three 2/2s and a 1/1 Sage against a Wall and a Bear: the attack takes 2 at least, and the Sage's
    ability the other 3 after combat, if it is alive: it must stay home. The idle abilities give the
    search something else to look at than the many blocks."""
    net, marking = main1({"Raider": (RAIDER, 3), "Sage": (creature("Sage", 1, 1), 1)},
                         {"Wall": (WALL, 1), "Bear": (BEAR, 1)}, 5)
    for zone in ("bf", "tapped"):
        net.add(Transition(f"smite{zone}", "activate", "me", inputs=[("fuel:me", const(1))],
                           reads=[(sorcery_window("me"), const(1)), (f"{zone}:me:Sage", const(1))],
                           outputs=[("lifeLost:opponent", const(3))]))
    for i in range(8):
        net.add(Transition(f"idle{i}", "activate", "me", inputs=[(f"spare{i}:me", const(1))],
                           outputs=[(f"done{i}:me", const(1))]))
        marking[f"spare{i}:me"] = 1.0
    return net, {**marking, "fuel:me": 1.0}


def test_the_judge_takes_an_attack_one_block_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = siege()
    budget = 40  # too few to take every block at once, from the attack on
    monkeypatch.setattr(subgoal, "JUDGE_AT_ONCE", budget)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=budget, max_seconds=60).status != "proven"
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    result = planner.plan(marking, max_seconds=60)
    assert result is not None and result.status == "proven" and result.verified is True
    assert planner.counts["byCases"] == 1 and planner.counts["reached"] == 1  # the root's own attack
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert "attack:me:Raider" in mine and "attack:me:Sage" not in mine


def test_an_attack_with_a_block_that_holds_is_no_proof_by_cases() -> None:
    # at 6 life the Bear takes the Sage if it attacks, and 2 + 3 is not enough if it stays home
    net, marking = siege()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    for life, wins in ((5.0, True), (6.0, False)):
        combat = net.settle(net.fire({**marking, "startLife:opponent": life}, "pass:me:main1"))
        assert planner._by_cases(combat, float("inf")) is wins


def test_a_block_that_held_is_looked_at_first_against_the_next_plan() -> None:
    net, marking = siege()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    lost = net.settle(net.fire({**marking, "startLife:opponent": 6.0}, "pass:me:main1"))
    counts = planner.counts
    assert not planner._by_cases(lost, float("inf"))
    attacks = sum(counts[f"heldBlock.{why}"] for why in ("refuted", "unproven", "budget"))
    assert planner._held and attacks >= 1
    again = counts["heldBlock.again"]
    # the same position again, as another plan would reach it: every attack meets a block that held
    assert not planner._by_cases(lost, float("inf"))
    assert counts["heldBlock.again"] - again == attacks
    # an order only: a position that wins is still proven, and the next `plan` starts with none
    won = net.settle(net.fire(marking, "pass:me:main1"))
    assert planner._by_cases(won, float("inf"))
    planner._held[("an older block",)] = None
    assert planner.plan(marking, max_seconds=60) is not None and ("an older block",) not in planner._held


def test_a_move_before_combat_that_makes_the_finish_possible_is_found() -> None:
    # the ability needs a token that only a move of the first main phase makes
    net, marking = smite()
    net.add(Transition("kindle", "activate", "me", inputs=[("wood:me", const(1))],
                       reads=[("phase:me:main1", const(1))], outputs=[("fuel:me", const(1))]))
    marking.update({"fuel:me": 0.0, "wood:me": 1.0})
    search = AndOrSearch(net, "me")
    assert after_combat(search, marking) is None
    effort = Effort(100.0)
    found = [r for r in SubgoalSearch(net).after_combat(search, marking, float("inf"), effort) if r is not None]
    assert [[s.transition for move in r.moves for s in move] for r in found] == \
        [["kindle", "pass:me:main1"], ["kindle", "smite", "pass:me:main1"]]  # kept for after, then used at once
    assert found[0].marking["phase:me:beginCombat"] == 1 and effort.closest == 0.0


def test_the_search_after_combat_gives_up_where_the_cards_never_finish() -> None:
    net, marking = smite(face=False)
    net.add(Transition("idle", "activate", "me", inputs=[("spare:me", const(1))], outputs=[("done:me", const(1))]))
    marking["spare:me"] = 10.0 * BARREN
    search = SubgoalSearch(net)
    assert not any(search.after_combat(AndOrSearch(net, "me"), marking, float("inf"), Effort(100.0)))
    assert search.expanded <= BARREN + 1


def test_an_estimate_that_misleads_leaves_every_other_turn_to_the_others() -> None:
    turns = Turns()
    for i in range(20):  # a family of positions the relaxed game wins at once, one line longer each
        turns.push(0.0, 3.0, {"easy": float(i)}, ((Step("move"),),) * (i + 1))
    turns.push(4.0, 3.0, {"later": 2.0}, ((Step("move"),),) * 2)
    turns.push(4.0, 3.0, {"later": 1.0}, ((Step("move"),),))
    turns.push(UNPAID, 0.0, {"never": 1.0}, ())
    order = [turns.pop()[1] for _ in range(23)]
    assert order[0] == {"easy": 0.0}  # the best estimate first
    assert order.index({"later": 1.0}) < order.index({"later": 2.0}) <= 7  # best first alone: after all 20
    assert order[-1] == {"never": 1.0}  # no finish at all: only once nothing else is left
    assert not turns and {tuple(at.items()) for at in order} == {
        *((("easy", float(i)),) for i in range(20)), (("later", 1.0),), (("later", 2.0),), (("never", 1.0),)}


def test_attacking_at_once_costs_the_search_after_combat_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = smite()
    net.add(Transition("kindle", "activate", "me", inputs=[("wood:me", const(1))],
                       reads=[("phase:me:main1", const(1))], outputs=[("fuel:me", const(1))]))
    marking.update({"fuel:me": 1.0, "wood:me": 1.0})
    efforts: list[Effort] = []
    made: list[int] = []
    after = SubgoalSearch.after_combat

    def watched(self: SubgoalSearch, judge: Any, at: Any, deadline: float, effort: Effort) -> Any:
        efforts.append(effort)
        return after(self, judge, at, deadline, effort)

    def refused(self: SubgoalPlanner, *_: Any) -> None:
        made.append(efforts[0].made)
        self.counts["judgeNodes"] += 1000

    monkeypatch.setattr(SubgoalSearch, "after_combat", watched)
    monkeypatch.setattr(SubgoalPlanner, "_judge", refused)
    SubgoalPlanner(AndOrSearch(net, "me")).plan(marking, max_seconds=60)
    assert len(made) >= 3 and made[1] - made[0] < 1000 <= made[2] - made[1]


# -- having X, do I win -----------------------------------------------------------------------------


def test_a_position_that_reaches_the_subgoal_and_does_not_win_is_dropped() -> None:
    # "the fuel is spent" holds after either choice; tapping my own Ox comes first and loses
    net, marking = owed()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    goal = Subgoal("test", "the fuel spent, nothing owed",
                   (Guard("fuel:me", "<=", const(0)), Guard("trig:me:Herald:0", "<=", const(0))))
    result = planner.plan(marking, max_seconds=60, goals=[goal])
    assert result is not None and result.status == "proven" and result.verified is True
    assert (planner.counts["reached"], planner.counts["rejected"], planner.counts["proven"]) == (2, 1, 1)


def test_a_position_the_bound_calls_short_gets_a_short_look() -> None:
    net, marking = main1({"Ox": (OX, 1)}, {"Wall": (WALL, 1)}, 5)
    net.add(Transition("wait", "activate", "me", inputs=[("fuel:me", const(1))], outputs=[("spent:me", const(1))]))
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    goal = Subgoal("test", "the fuel spent", (Guard("spent:me", ">=", const(1)),))
    assert planner.plan({**marking, "fuel:me": 1.0}, max_seconds=60, goals=[goal]) is None
    assert planner.counts["short"] == planner.counts["rejected"] == 1
    assert planner.counts["judgeNodes"] <= JUDGE_SHORT


def test_the_planner_leaves_a_position_where_the_opponent_may_answer() -> None:
    net, marking = snares()
    judge = AndOrSearch(net, "me")
    planner = SubgoalPlanner(judge)
    judge.holdings = Holdings({}, unseen=10.0, hand=2.0)
    assert planner.plan(marking) is None and planner.counts["skipped.hiddenHand"] == 1
    judge.holdings = None
    assert planner.plan({**marking, "phase:me:main1": 0.0, "phase:me:declareAttackers": 1.0}) is None
    assert planner.counts["skipped.notMain"] == 1


# -- the switch -------------------------------------------------------------------------------------


def ask(agent: AdversarialPlannerAgent, net: PetriNet, marking: dict[str, float]) -> tuple[Any, AndOrSearch]:
    """The agent's proof search at `marking` (no Engine position behind it: the line's baseline
    only is read from the raw state)."""
    raw = {"turnNumber": 3, "step": "main1", "activePlayer": 0,
           "players": [{"id": p, "life": 20, "library": [], "hand": [], "battlefield": [], "graveyard": []}
                       for p in (ME, THEM)]}
    decision = Decision("d", ME, {"id": "d", "kind": "attackers", "options": [], "playerId": ME}, Game(raw, ME))
    search = AndOrSearch(net, "me")
    return agent._prove_here(decision, net, search, marking, time.perf_counter())[1], search


def test_it_is_off_by_default_and_the_environment_turns_it_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPDECK_SUBGOAL_PLANNER", raising=False)
    assert default_subgoal_planner() == "none" and AdversarialPlannerAgent(Stub()).subgoal_planner == "none"
    for told, name in (("1", "combat-bound"), ("combat-bound", "combat-bound"), ("0", "none"), ("other", "none")):
        monkeypatch.setenv("DEEPDECK_SUBGOAL_PLANNER", told)
        assert AdversarialPlannerAgent(Stub()).subgoal_planner == name
    assert AdversarialPlannerAgent(Stub(), subgoal_planner="none").subgoal_planner == "none"
    net, _ = main1({"Ox": (OX, 1)}, {}, 5)
    assert SUBGOAL_PLANNERS["none"](AndOrSearch(net, "me")) is None
    assert isinstance(SUBGOAL_PLANNERS["combat-bound"](AndOrSearch(net, "me")), SubgoalPlanner)


def test_the_agent_plays_the_planners_line_when_it_is_on() -> None:
    net, marking = snares()
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=60000, subgoal_planner="combat-bound", subgoal_share=0.9)
    found, _ = ask(agent, net, marking)
    assert found.status == "found" and agent._line is not None and agent._line["verified"] is True
    assert net.transitions[agent._first_action(net, found.plan).transition].card == "Snare"  # type: ignore[union-attr]
    assert agent.counters["subgoal.proven.single_block"] == 1 and agent.counters["pns.proven"] == 1


def test_the_search_is_todays_when_it_is_off_and_when_it_finds_nothing() -> None:
    net, marking = snares(life=20)  # no subgoal wins at 20 life
    plain = AndOrSearch(net, "me")
    plain.accelerate = True
    expected = plain.prove(marking, max_nodes=60, max_seconds=60)
    for name in ("none", "combat-bound"):
        agent = AdversarialPlannerAgent(Stub(), pns_nodes=60, first_pns_ms=60000, subgoal_planner=name)
        found, search = ask(agent, net, marking)
        assert found.nodes == expected.nodes and agent.counters[f"pns.{expected.status}"] == 1
        assert len(search._table) == len(plain._table) and dict(search.disproofs) == dict(plain.disproofs)
        assert any(k.startswith("subgoal.") for k in agent.counters) is (name != "none")


class Workers:
    """In place of the worker processes (`ParallelProver`): what the agent asked, in order."""

    def __init__(self, *, settled: bool = False, over: bool = False) -> None:
        self.asked: list[str] = []
        self.last: list[dict[str, Any]] = []
        self.seconds = 0.0
        self._settled, self._over = settled, over

    def start(self, search: AndOrSearch, marking: Any, *, max_nodes: int, max_seconds: float, beside: int) -> None:
        self.asked.append("start")
        self.seconds = max_seconds

    def settled(self) -> bool:
        return self._settled

    def over(self) -> bool:
        return self._over

    def drop(self) -> None:
        self.asked.append("drop")

    def finish(self) -> AdversarialResult:
        self.asked.append("finish")
        return AdversarialResult("pns", "budget", nodes=7)


def beside(net: PetriNet, marking: dict[str, float], workers: Workers, **settings: Any) -> tuple[Any, AdversarialPlannerAgent]:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=60000, subgoal_planner="combat-bound", workers=4, **settings)
    agent._prover = workers
    return ask(agent, net, marking)[0], agent


def test_a_planner_that_fails_takes_no_time_from_the_workers() -> None:
    net, marking = snares(life=20)  # no subgoal wins at 20 life
    workers = Workers()
    found, agent = beside(net, marking, workers)
    assert workers.asked == ["start", "finish"] and workers.seconds == 60.0  # the whole budget, before the planner
    assert found.status == "budget" and found.nodes == 7
    assert agent.counters["subgoal.nodes"] > 0 and agent.counters["subgoal.stopped"] == 0


def test_a_line_the_planner_finds_ends_the_workers_search() -> None:
    net, marking = snares()
    workers = Workers()
    found, agent = beside(net, marking, workers)
    assert workers.asked == ["start", "drop"]
    assert found.status == "found" and agent._line is not None and agent._line["verified"] is True


def test_the_planner_stops_once_the_workers_are_done() -> None:
    net, marking = snares()
    for workers, share in ((Workers(settled=True), 0.25), (Workers(over=True), 0.0)):
        _, agent = beside(net, marking, workers, subgoal_share=share)
        assert workers.asked == ["start", "finish"]
        assert agent.counters["subgoal.stopped"] == 1 and agent.counters["subgoal.nodes"] == 0
    # ended without an answer (out of nodes): the planner still has its share
    workers = Workers(over=True)
    found, _ = beside(net, marking, workers, subgoal_share=0.9)
    assert workers.asked == ["start", "drop"] and found.status == "found"
