"""The whole-line search (`line_search.py`) and the count of what the resources left can take
(`resource_bound.py`), on hand-made moves over a small net."""

from __future__ import annotations

import random
import time
from collections import Counter
from typing import Any

import pytest
from test_effect_graph_combat_bound import WALL, main1

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.line_search import Depth, Spent
from deepdeck_examples.effect_graph.petri import (
    Guard,
    Least,
    Lin,
    PetriNet,
    Transition,
    const,
    tokens,
)
from deepdeck_examples.effect_graph.petri_net import carried_const
from deepdeck_examples.effect_graph.resource_bound import Program, ResourceBound
from deepdeck_examples.effect_graph.subgoal import Effort, SubgoalPlanner

MAIN = ("phase:me:main1", const(1))


def smithy(life: int, wood: int = 3, *, answer: list[tuple[str, Any]] | None = None,
          takes: str | None = None) -> tuple[PetriNet, dict[str, float]]:
    """A wood burns for 1, or becomes a coal; two coals burn for 5. `answer`: what an ability the
    opponent may use once puts in play, `takes` a token it also takes."""
    net, marking = main1({}, {"Wall": (WALL, 1)}, life)
    for place in ("wood:me", "coal:me", "charge:opponent", "shield:opponent"):
        net.place(place, "resource", place.split(":")[1])
    net.add(Transition("burn", "activate", "me", inputs=[("wood:me", const(1))], reads=[MAIN],
                       outputs=[("lifeLost:opponent", const(1))]))
    net.add(Transition("char", "activate", "me", inputs=[("wood:me", const(1))], reads=[MAIN],
                       outputs=[("coal:me", const(1))]))
    net.add(Transition("blaze", "activate", "me", inputs=[("coal:me", const(2))], reads=[MAIN],
                       outputs=[("lifeLost:opponent", const(5))]))
    if answer is not None:
        net.add(Transition("answer", "activate", "opponent", outputs=answer, reads=[MAIN],
                           inputs=[("charge:opponent", const(1)), *([(takes, const(1))] if takes else [])]))
        marking["charge:opponent"] = 1.0
    return net, {**marking, "wood:me": float(wood)}


def line_of(planner: SubgoalPlanner, marking: dict[str, float]) -> list[str]:
    counts: Counter[str] = Counter()
    for found in planner.reacher.burn(planner.judge, marking, float("inf"), Effort(1.0), counts):
        if found is not None:
            return [s.transition for move in found.moves for s in move]
    return []


def test_the_program_finds_the_best_mix() -> None:
    np = pytest.importorskip("numpy")
    a, b, c = np.array([[1.0, 2.0], [3.0, 1.0]]), np.array([4.0, 6.0]), np.array([3.0, 4.0])
    mix = Program(a, b, c)
    assert mix.best == pytest.approx(9.6, abs=1e-3)  # x = (1.6, 1.2)
    assert mix.reaches(8, 60) and not mix.reaches(9, 60)  # whole numbers: (0, 2) at best
    assert mix.reaches(9, 1)  # not looked at far enough: it may
    assert Program(np.array([[-1.0]]), np.array([1.0]), np.array([1.0])).best == float("inf")


def test_the_margin_counts_what_every_resource_left_may_still_do() -> None:
    net, marking = smithy(6)
    bound = ResourceBound(net)
    assert bound.margin(marking) == pytest.approx(1.5, abs=1e-3)  # 7.5 at most: three woods as coals
    assert bound.margin({**marking, "wood:me": 2.0, "lifeLost:opponent": 1.0}) == pytest.approx(0.0, abs=1e-3)
    # a wood burnt for 1 twice: what is left takes 2.5 of the 4
    assert bound.margin({**marking, "wood:me": 1.0, "lifeLost:opponent": 2.0}) == pytest.approx(-1.5, abs=1e-3)
    assert bound.margin({**marking, "wood:me": 0.0}) == -6.0
    # half a blaze is no blaze: 7.5 on paper, 6 in whole moves
    assert bound.margin({**marking, "startLife:opponent": 7.0}) == -1.0


def test_a_move_whose_place_never_fills_is_not_counted() -> None:
    net, marking = smithy(6)
    net.add(Transition("miracle", "activate", "me", inputs=[("never:me", const(1))], outputs=[("lifeLost:opponent", const(99))]))
    assert ResourceBound(net).margin(marking) == pytest.approx(1.5, abs=1e-3)


def test_a_weight_that_counts_cards_counts_those_there() -> None:
    net, marking = smithy(6)
    net.add(Transition("crowd", "activate", "me", inputs=[("wood:me", const(3))], reads=[MAIN],
                       outputs=[("lifeLost:opponent", Least(const(20), tokens("bf:me:Imp", 4.0)))]))
    assert ResourceBound(net).margin({**marking, "bf:me:Imp": 3.0}) == pytest.approx(6.0, abs=1e-3)


def test_a_transfer_makes_no_token() -> None:
    net, marking = smithy(6)
    net.add(Transition("swap", "activate", "me", reads=[MAIN], transfers=[("wood:me", "coal:me")]))
    assert ResourceBound(net).margin(marking) == pytest.approx(1.5, abs=1e-3)


def test_the_line_wastes_nothing_on_the_way() -> None:
    net, marking = smithy(6)
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    line = line_of(planner, marking)
    assert sorted(line) == ["blaze", "burn", "char", "char"]


def test_no_search_where_the_resources_cannot_do_it() -> None:
    net, marking = smithy(8)
    counts: Counter[str] = Counter()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    assert list(planner.reacher.burn(planner.judge, marking, float("inf"), Effort(1.0), counts)) == []
    assert counts == {"line.short": 1}


def test_each_hand_left_has_its_turn_and_nothing_is_lost() -> None:
    class Known:  # (the margins written on the positions)
        player = "me"

        def margin(self, marking: dict[str, float]) -> float:
            return marking["margin"]

    counts: Counter[str] = Counter()
    waiting = Depth(Known(), counts)  # type: ignore[arg-type]
    for i, (margin, hand) in enumerate([(3, "Zap"), (2.5, "Zap"), (1, ""), (2, "Zap"), (-1, "")]):
        waiting.push(5.0, float(i), ({"margin": margin, **({f"hand:me:{hand}": 1.0} if hand else {})}, ()))
    order = []
    while (taken := waiting.take()) is not None:
        order.append(taken[0])
    assert order == [3, 1, 2.5, 2]  # the empty hand second, the hopeless one dropped
    assert counts["line.dropped"] == 1


def test_a_position_is_valued_only_when_its_turn_comes() -> None:
    net, marking = smithy(6, wood=9)
    counts: Counter[str] = Counter()
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    found = next(f for f in planner.reacher.burn(planner.judge, marking, float("inf"), Effort(1.0), counts) if f is not None)
    assert found and counts["line.valued"] <= planner.reacher.generated


def judged(net: PetriNet, marking: dict[str, float], seconds: float = float("inf")) -> tuple[SubgoalPlanner, Any]:
    """The line found with the opponent passing, given to the judge."""
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    root = planner.judge.net.settle(marking)
    found = next(f for f in planner.reacher.burn(planner.judge, root, float("inf"), Effort(1.0), Counter()) if f is not None)
    return planner, planner._judge(root, found, time.perf_counter() + seconds)


def test_the_line_is_played_on_after_an_answer_that_changes_nothing() -> None:
    net, marking = smithy(6, answer=[("shield:opponent", const(1))])
    net.transitions["blaze"].guards.append(Guard("shield:opponent", "<=", const(3)))  # (a place that counts)
    planner, result = judged(net, marking)
    assert result is not None and result.status == "proven" and result.verified is True
    assert planner.counts["line.held"] == 1
    assert planner.counts["judgeNodes"] == 0  # the replay is the whole proof
    answered = [c for c in planner.judge._table.values() if c.marking.get("shield:opponent")]
    assert answered  # the answer is in the tree, not assumed away


def test_an_answer_that_leads_back_to_the_same_position_asks_nothing() -> None:
    net, marking = smithy(6, answer=[("shield:opponent", const(1))])  # nothing reads the shield
    planner, result = judged(net, marking)
    assert result is not None and result.verified is True and planner.counts["line.held"] == 1


def test_an_answer_that_breaks_the_line_leaves_no_proof() -> None:
    net, marking = smithy(6, answer=[("shield:opponent", const(1))], takes="coal:me")
    planner, result = judged(net, marking)
    assert result is None and planner.counts["line.held"] == 0


def test_the_judge_goes_on_from_an_answer_the_line_does_not_survive() -> None:
    # a wood to spare: another coal is made after the answer
    net, marking = smithy(5, answer=[("shield:opponent", const(1))], takes="coal:me")
    planner, result = judged(net, marking)
    assert result is not None and result.verified is True
    assert planner.counts["line.held"] == 0


def toll(net: PetriNet, marking: dict[str, float], *ways: tuple[str, float]) -> None:
    """The coals now ask the opponent to choose: each of `ways` gives them back that much life."""
    net.place("owed:opponent:toll", "rule", "opponent")
    net.transitions["char"].outputs.append(("owed:opponent:toll", const(1)))
    for name, life in ways:
        net.add(Transition(f"toll:{name}", "sacrifice", "opponent", inputs=[("owed:opponent:toll", const(1))],
                           outputs=[("lifeGained:opponent", const(life))], provenance={"owes": "owed:opponent:toll"}))


def test_a_choice_the_opponent_owes_is_part_of_the_line_and_every_way_is_proven() -> None:
    net, marking = smithy(4)
    toll(net, marking, ("little", 0.0), ("more", 1.0))
    planner, result = judged(net, marking)
    assert planner.judge._owed_places
    assert result is not None and result.verified is True and planner.counts["line.held"] == 1
    ways = {steps[-1].transition for node in planner.judge._table.values() for steps, _ in node.children or [] if steps}
    assert {"toll:little", "toll:more"} <= ways


def test_the_choice_supposed_is_the_one_that_leaves_me_the_least() -> None:
    net, marking = smithy(6)
    toll(net, marking, ("little", 0.0), ("more", 1.0))
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    assert line_of(planner, marking) == []  # 6 at most, and they have 8 by then


def test_a_death_uses_up_the_toughness_the_creature_has_now() -> None:
    net, marking = smithy(1, wood=2)
    net.transitions["burn"].outputs = [("toughEot:me:Imp", carried_const(-1.0))]
    del net.transitions["blaze"], net.transitions["char"]
    net.add(Transition("dies", "die", "me", inputs=[("bf:me:Imp", const(1))], outputs=[("lifeLost:opponent", const(1))],
                       guards=[Guard("toughEot:me:Imp", "<=", Lin(-2.0, ((-1.0, "tough:me:Imp", False),), floor=-1e9))]))
    marking["bf:me:Imp"] = 1.0
    bound = ResourceBound(net)
    assert bound.margin(marking) == pytest.approx(0.0, abs=1e-3)  # a 2/2, two woods
    assert bound.margin({**marking, "tough:me:Imp": 1.0}) < 0  # a counter on it: one wood short
    assert bound.margin({**marking, "tough:me:Imp": 1.0, "toughEot:me:Imp": -1.0}) == pytest.approx(0.0, abs=1e-3)


def test_one_sweep_kills_a_card_once_even_if_it_comes_back() -> None:
    net, marking = smithy(1, wood=1)
    net.transitions["burn"].outputs = [(f"toughEot:me:{k}", carried_const(-1.0)) for k in ("Imp", "Imp [-1]")]
    del net.transitions["blaze"], net.transitions["char"]
    for kind, toughness, after in (("Imp", 1.0, "bf:me:Imp [-1]"), ("Imp [-1]", 1.0, "gy:me:Imp")):
        net.add(Transition(f"dies:{kind}", "die", "me", inputs=[(f"bf:me:{kind}", const(1))],
                           outputs=[("lifeLost:opponent", const(1)), (after, const(1))],
                           guards=[Guard(f"toughEot:me:{kind}", "<=", Lin(-toughness, ((-1.0, f"tough:me:{kind}", False),), floor=-1e9))]))
    marking["bf:me:Imp"] = 1.0
    assert ResourceBound(net).margin(marking) == pytest.approx(0.0, abs=1e-3)
    assert ResourceBound(net).margin({**marking, "startLife:opponent": 2.0}) < 0
    assert ResourceBound(net).margin({**marking, "startLife:opponent": 2.0, "wood:me": 2.0}) >= 0


def lands(net: PetriNet, marking: dict[str, float], n: int, gives: float = 1) -> None:
    """`n` lands of the opponent, and a shield they buy with one mana."""
    net.add(Transition("tap", "mana", "opponent", inputs=[("bf:opponent:Land", const(1))],
                       outputs=[("tapped:opponent:Land", const(1)), ("mana:opponent", const(gives))]))
    net.add(Transition("shield", "activate", "opponent", inputs=[("mana:opponent", const(1))],
                       outputs=[("ward:opponent:Ox", const(1))]))
    marking["bf:opponent:Land"] = float(n)


def test_what_the_opponent_spends_for_nothing_is_not_played_out(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = smithy(6)
    lands(net, marking, 4, gives=3)
    net.transitions["hit"] = Transition("hit", "hit", "me", reads=[("phase:me:combatDamage", const(1)),
                                                                  ("ward:opponent:Ox", const(1))])  # (they differ by it)
    nodes = []
    for _ in range(2):
        planner, result = judged(net, marking)
        assert result is not None and result.verified is True and planner.counts["line.held"] == 1
        nodes.append(planner.counts["replay.nodes"])
        monkeypatch.setattr(Spent, "only", lambda *_: False)
    assert 4 * nodes[0] < nodes[1]  # not one position per number of shields and of lands left


def test_a_shield_the_line_meets_is_played_out() -> None:
    net, marking = smithy(6)
    lands(net, marking, 1)
    net.transitions["blaze"].guards.append(Guard("ward:opponent:Ox", "<=", const(0)))
    planner, result = judged(net, marking)
    assert planner.counts["line.held"] == 0 and planner.counts["replay.covered"] == 0


def test_an_answer_that_works_is_found_whatever_was_spent_before_it() -> None:
    net, marking = smithy(6)
    lands(net, marking, 3)
    # three mana at once put the fire out: the shields before it are nothing new, that answer is
    net.add(Transition("douse", "activate", "opponent", inputs=[("mana:opponent", const(3)), ("wood:me", const(1))]))
    planner, result = judged(net, marking)
    assert result is None and planner.counts["line.held"] == 0


def any_smithy(seed: int) -> tuple[PetriNet, dict[str, float]]:
    """The smithy against an opponent with a few abilities drawn at random: shields, some read by my moves;
    owed shields; lands to tap, count, take back or lose."""
    pick = random.Random(seed)
    net, marking = smithy(pick.choice([5, 6, 7]), wood=pick.choice([3, 4]))
    lands(net, marking, pick.randint(1, 3), gives=pick.choice([1, 2, 3]))
    bf, tapped, ward, owed = "bf:opponent:Land", "tapped:opponent:Land", "ward:opponent:Ox", "wardPick:opponent"
    mana = ("mana:opponent", const(pick.randint(1, 3)))
    net.add(Transition("owe", "activate", "opponent", inputs=[("mana:opponent", const(1))], outputs=[(owed, const(1))]))
    for name in (ward, "ward:opponent:Elk"):
        net.add(Transition(f"pick:{name}", "activate", "opponent", inputs=[(owed, const(1))], outputs=[(name, const(1))]))
    net.add(Transition("pick:none", "activate", "opponent", inputs=[(owed, const(1))]))
    more = [
        Transition("douse", "activate", "opponent", inputs=[mana, ("wood:me", const(1))]),
        Transition("heal", "activate", "opponent", inputs=[mana, ("lifeLost:opponent", const(1))]),
        Transition("untap", "activate", "opponent", inputs=[("mana:opponent", const(3)), (tapped, const(1))], outputs=[(bf, const(1))]),
        Transition("bury", "activate", "opponent", inputs=[(bf, const(1)), ("coal:me", const(1))]),
        Transition("flood", "activate", "opponent", inputs=[(tapped, const(2)), ("coal:me", const(1))]),
        Transition("break", "activate", "opponent", inputs=[(ward, const(2)), ("coal:me", const(1))]),
    ]
    for t in pick.sample(more, pick.randint(0, 2)):
        net.add(t)
    guards = [Guard(ward, "<=", const(pick.randint(0, 2))), Guard(tapped, "<=", const(1)), Guard(bf, "<=", const(2)),
              Guard("mana:opponent", "<=", const(0)), Guard(bf, ">=", Lin(1.0, ((-1.0, tapped, False),), floor=0.0))]
    if pick.random() < 0.4:
        net.transitions[pick.choice(["burn", "char", "blaze"])].guards.append(pick.choice(guards))
    return net, marking


@pytest.mark.parametrize("seed", range(40))
def test_a_line_held_by_the_short_way_is_held_by_the_long_one(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    short, long = held_both_ways(seed, monkeypatch)
    assert short == long


def held_both_ways(seed: int, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    held = []
    for way in ("short", "long"):
        net, marking = any_smithy(seed)
        if way == "long":
            monkeypatch.setattr(Spent, "only", lambda *_: False)
        planner = SubgoalPlanner(AndOrSearch(net, "me"))
        root = planner.judge.net.settle(marking)
        found = next((f for f in planner.reacher.burn(planner.judge, root, float("inf"), Effort(1.0), Counter())
                      if f is not None), None)
        if found is None:
            return [0, 0]
        planner._judge(root, found, time.perf_counter() + 20)
        held.append(planner.counts["line.held"])
    return held


def test_an_opponent_who_can_answer_for_ever_is_not_followed_for_ever() -> None:
    net, marking = smithy(6)
    lands(net, marking, 1, gives=3)
    net.add(Transition("untap", "activate", "opponent", inputs=[("mana:opponent", const(1)), ("tapped:opponent:Land", const(1))],
                       outputs=[("bf:opponent:Land", const(1))]))
    net.transitions["burn"].guards.append(Guard("mana:opponent", "<=", const(500)))  # (their mana counts)
    planner, _ = judged(net, marking, 5)
    assert planner.counts["line.held"] == 0


def spent(change: dict[str, float], *more: Transition) -> bool:
    net, marking = smithy(6)
    lands(net, marking, 4, gives=3)
    for t in more:
        net.add(t)
    return Spent(net, "me", marking).only({**marking, **change}, marking)


def test_a_position_is_spent_only_by_what_the_opponent_alone_uses() -> None:
    tapped = {"bf:opponent:Land": 3.0, "tapped:opponent:Land": 1.0}
    assert spent({}) and spent(tapped) and spent({"ward:opponent:Ox": 2.0})
    assert spent({**tapped, "mana:opponent": 3.0})  # all that land gives
    assert not spent({**tapped, "mana:opponent": 4.0}) and not spent({"mana:opponent": 1.0})
    assert not spent({"bf:opponent:Land": 3.0})  # destroyed, not tapped
    assert not spent({"bf:opponent:Land": 5.0, "tapped:opponent:Land": -1.0})
    assert not spent({"wood:me": 1.0})  # nothing of mine
    mine = Transition("steal", "activate", "me", reads=[("tapped:opponent:Land", const(1))])
    assert not spent(tapped, mine)  # my move asks for a tapped land
    untap = Transition("untap", "activate", "opponent", inputs=[("tapped:opponent:Land", const(1))],
                       outputs=[("bf:opponent:Land", const(1))])
    assert not spent(tapped, untap)  # theirs too: a tapped land is something to have
    both = Lin(1.0, ((-1.0, "tapped:opponent:Land", False),), floor=0.0)
    count = Transition("count", "activate", "me", guards=[Guard("bf:opponent:Land", ">=", both)])
    assert spent(tapped, count)  # a count of the lands, tapped or not
    ready = Transition("ready", "activate", "me", guards=[Guard("bf:opponent:Land", "<=", const(3))])
    assert not spent(tapped, ready)


def test_a_line_proven_once_is_tried_first_from_the_next_position() -> None:
    net, marking = smithy(6)
    planner = SubgoalPlanner(AndOrSearch(net, "me"))
    line = next(f.moves for f in planner.reacher.burn(planner.judge, marking, float("inf"), Effort(1.0), Counter())
                if f is not None)
    planner.line = line
    here = net.fire(marking, net.transitions[line[0][0].transition])
    again = planner.plan(here, max_seconds=30)
    assert again is not None and again.verified is True and planner.counts["proven.again"] == 1
    assert list(planner.line) == list(line[1:])
