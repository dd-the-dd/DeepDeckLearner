"""The defender's block declarations best defence first, one reply per outcome (`block_order.py`).

Small hand-built combats (synthetic test cards): the order the declarations come in, the
grouping by the marking as combat ends, the verdicts against today's order (`declared`), and the
damage an attack deals whatever they block (`guaranteed_damage`).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest
from test_effect_graph_petri_combat import creature, setup, to_step
from test_net_adversary import Stub
from test_search_golden import CASES

from deepdeck_examples.effect_graph.adversarial import (
    AdversarialResult,
    AndOrSearch,
    Landmarks,
    Node,
    marking_key,
)
from deepdeck_examples.effect_graph.components import BLOCK_ORDERS, SEARCHES
from deepdeck_examples.effect_graph.petri import Transition, const
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

Board = dict[str, tuple[dict[str, Any], int]]

BEAR, PUP, BAT = creature("Bear", 2, 2), creature("Pup", 1, 1), creature("Bat", 1, 1, "flying")
WURM, OX, WOLF = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Wolf", 3, 3)
DRAKE = creature("Drake", 3, 3, "flying")


def at_blocks(mine: Board, theirs: Board, life: int = 20) -> tuple[Any, dict[str, float]]:
    """Every creature of `mine` attacks; the opponent, at `life`, is about to declare blocks."""
    net, marking = setup(mine, theirs)
    marking["startLife:opponent"] = life
    for name, (_, count) in mine.items():
        for _ in range(count):
            marking = net.fire(marking, f"attack:me:{name}")
    return net, to_step(net, marking, "declareBlockers")


def blocks(steps: Any) -> Counter[str]:
    count: Counter[str] = Counter()
    for step in steps:
        count[step.transition] += step.times
    return count


def best_first(net: Any) -> AndOrSearch:
    return BLOCK_ORDERS["best-first"](AndOrSearch(net, "me"))


def survives(search: AndOrSearch, marking: dict[str, float]) -> bool:
    return search.terminal(search._combat_outcome(marking)[0], horizon=False) != "win"


def moves(result: AdversarialResult) -> list[tuple[str, list[str]]]:
    return [(side, [f"{s.transition}x{s.times}" for s in steps]) for steps, side in result.line]


FLIER = ({"Drake": (DRAKE, 1), "Pup": (PUP, 1)}, {"Bat": (BAT, 1), "Bear": (BEAR, 1)})
"""A 3/3 flier and a 1/1 against a 1/1 flier and a 2/2, the defender at 3: it lives only if the
Bat chumps the Drake."""
CHUMP = "block:me:Drake:opponent:Bat"

SWARM = ({"Wurm": (WURM, 1), "Ox": (OX, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 3)})
"""Two 5/5s and a 1/1 against three 2/2s, the defender at 10: it must stop a 5/5."""
ALL_ON_PUP = Counter({"block:me:Pup:opponent:Bear": 1, "block:me:Pup:opponent:Bear#help": 2})


@pytest.mark.parametrize("cap", [4096, 0])
def test_the_forced_block_comes_first(cap: int) -> None:
    # under the cap the declarations are sorted by the value of the position after combat; past
    # it (cap 0) they come lazily by the blocks' own gains: either way the chump is on top
    net, marking = at_blocks(*FLIER, life=3)
    search = best_first(net)
    search.verify_block_sets = cap
    order = search.best_block_sets(marking)
    chumped = [CHUMP in blocks(steps) for steps, _ in order]
    assert chumped[0] and sorted(chumped, reverse=True) == chumped  # every chump before the rest
    assert [survives(search, child) for _, child in order] == chumped
    # an order, not a filter: every declaration the net allows, once
    every = search._every_block_set(marking, search._blocks, limit=4096) or []
    assert len(every) > 2
    assert sorted(marking_key(child) for _, child in order) == sorted(marking_key(child) for _, child in every)


def test_an_evaluator_may_value_the_blocks() -> None:
    net, marking = at_blocks(*FLIER, life=3)
    search = BLOCK_ORDERS["best-first"](AndOrSearch(net, "me"), evaluator="race-v1")
    assert search.block_value_name == "race-v1" and search.block_evaluator is not None
    order = search.best_block_sets(marking)
    assert CHUMP in blocks(order[0][0])  # staying alive comes before any estimate
    assert BLOCK_ORDERS["declared"](search).block_evaluator is None and search.block_order == "declared"


def test_every_blocker_on_the_small_attacker_comes_late() -> None:
    net, marking = at_blocks(*SWARM, life=10)
    search = best_first(net)
    order = search.best_block_sets(marking)
    index = [blocks(steps) for steps, _ in order].index(ALL_ON_PUP)
    alive = sum(survives(search, child) for _, child in order)
    assert 0 < alive <= index  # after every declaration the defender lives through
    search.verify_block_sets = 0  # the lazy order: every other declaration stops more
    lazy = [blocks(steps) for steps, _ in search.best_block_sets(marking)]
    assert len(lazy) == len(order) and lazy.index(ALL_ON_PUP) >= len(lazy) - 3
    assert lazy[0] == Counter({"block:me:Ox:opponent:Bear": 1, "block:me:Wurm:opponent:Bear": 1,
                               "block:me:Pup:opponent:Bear": 1})


def test_the_lazy_order_stops_when_asked() -> None:
    net, marking = at_blocks(*SWARM, life=10)
    search = best_first(net)
    search.verify_block_sets = 0
    assert len(search.best_block_sets(marking, limit=2)) == 2


def test_declarations_with_one_outcome_share_one_position() -> None:
    # a 1/1 into three 2/2s at 20 life: one Bear, two or three on it leave the same position as
    # combat ends (the Pup dead, the Bears home): one position to solve, behind each declaration
    net, marking = at_blocks({"Pup": (PUP, 1)}, {"Bear": (BEAR, 3)})
    search = best_first(net)
    sets = search.block_sets(marking, Landmarks())
    assert search.blocks_complete and len(sets) == 3
    ends = [dict(search._block_outcome(child)[1]) for _, child in sets]
    differ = sorted({place for end in ends for place in {*end, *ends[0]} if end.get(place, 0) != ends[0].get(place, 0)})
    assert not differ, [(place, [end.get(place, 0) for end in ends]) for place in differ]
    node = Node(marking, mine=False, blocks_ok=True)
    replies = search.grouped_block_sets(node, sets, set())
    assert [len(steps) for steps, _ in replies] == [1, 2, 3]  # among equals, the fewest blocks first
    assert (search.block_classes, search.block_covered) == (1, 2)
    shared = {id(reply.children[0][1]) for _, reply in replies if reply.children}
    assert len(shared) == 1 and all(reply.mine and reply.held for _, reply in replies)
    # each reply's one move is my passes to the end of combat
    passes = [s.transition for s in replies[0][1].children[0][0]]  # type: ignore[index]
    assert passes[0] == "pass:me:declareBlockers" and all(p.startswith("pass:me:") for p in passes)


def _block_replies(search: AndOrSearch, result: AdversarialResult) -> int:
    """The block declarations that are replies of the proof tree (its pass left out)."""
    assert result.root is not None
    return sum(len(node.children) - 1 for node in search.proof_nodes(result.root, mine=False)
               if node.blocks_ok and node.children)


THREE_WURMS = ({"Wurm": (WURM, 3)}, {"Bear": (BEAR, 2)})
"""Three 5/5s against two 2/2s at 5 life: one attacker always gets through."""


def _prove(order: str, mine: Board, theirs: Board, life: int, *, walk: int | None = None) -> tuple[
        AndOrSearch, AdversarialResult]:
    """The proof search from my declare-attackers step. `walk`: the search takes the natural
    blocks only (`max_block_sets` 0), and the verification walks `walk` declarations per pass."""
    net, marking = setup(mine, theirs)
    marking["startLife:opponent"] = life
    search = SEARCHES["pn-andor"](net, "me", block_order=order)
    search.accelerate = False
    if walk is not None:
        search.max_block_sets = 0
        search.verify_block_sets = walk
    return search, search.prove(marking, max_nodes=4000, max_seconds=120)


def test_the_search_explores_one_reply_per_outcome() -> None:
    declared, before = _prove("declared", *THREE_WURMS, life=5)
    grouped, after = _prove("best-first", *THREE_WURMS, life=5)
    assert (before.status, before.verified) == (after.status, after.verified) == ("proven", True)
    assert moves(before) == moves(after)
    # every declaration loses to my passes: none is a reply of the grouped tree
    assert _block_replies(declared, before) >= 3 and _block_replies(grouped, after) == 0
    assert grouped.block_covered >= 3 and declared.block_covered == 0
    # ... and the proof still names each of them among the responses it answers
    listed = [r["response"] for r in after.responses]
    assert sorted(listed) == sorted(r["response"] for r in before.responses) and len(listed) >= 3
    assert all(r["answer"].startswith("pass me declareBlockers") for r in after.responses)


def test_the_walk_credits_the_declarations_it_does_not_explore() -> None:
    declared, before = _prove("declared", *THREE_WURMS, life=5, walk=1)
    grouped, after = _prove("best-first", *THREE_WURMS, life=5, walk=1)
    assert (before.status, before.verified) == (after.status, after.verified) == ("proven", True)
    assert moves(before) == moves(after)
    assert before.verify["walked"] >= 3 and after.verify["walked"] >= 3
    assert after.verify["covered"] >= 3 and after.verify["classes"] == 0
    assert (before.verify["covered"], before.verify["classes"]) == (0, 0)
    assert grouped.sound(after.root) and declared.sound(before.root)  # type: ignore[arg-type]
    assert len(after.responses) >= 3  # the declarations the walk credited are listed too


def test_the_walk_meets_the_best_defence_first() -> None:
    # two 5/5s into two 2/2s at 5 life: they live only with a blocker on each attacker. At a node
    # whose blocks the search left out, the first declaration the verification settles is that one
    net, marking = at_blocks({"Wurm": (WURM, 1), "Ox": (OX, 1)}, {"Bear": (BEAR, 2)}, life=5)
    search = best_first(net)
    search.verify_block_sets = 1
    node = Node(marking, mine=False, blocks_ok=True, some_blocks=True, children=[((), Node(marking, mine=True))])
    replies, state = search.missing_replies(node)
    assert state == "partial" and search.walked == 1 and (search.block_classes, search.block_covered) == (1, 0)
    assert [blocks(steps) for steps, _ in replies] == [
        Counter({"block:me:Ox:opponent:Bear": 1, "block:me:Wurm:opponent:Bear": 1})]


@pytest.mark.parametrize("case", [name for name in CASES if not name.startswith("crank")])
def test_both_orders_give_the_same_verdict_on_the_golden_positions(case: str) -> None:
    verdicts = []
    for order in ("declared", "best-first"):
        net, marking, holdings = CASES[case][0]()
        search = SEARCHES["pn-andor"](net, "me", block_order=order)
        search.accelerate = False
        search.holdings = holdings
        result = search.prove(marking, max_nodes=CASES[case][1], max_seconds=600)
        verdicts.append((result.status, result.verified))
    assert verdicts[0] == verdicts[1]


def test_the_order_is_a_named_switch_and_declared_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    net, _ = setup({"Pup": (PUP, 1)}, {"Bear": (BEAR, 1)})
    monkeypatch.delenv("DEEPDECK_BLOCK_ORDER", raising=False)
    assert sorted(BLOCK_ORDERS) == ["best-first", "declared"]
    assert AndOrSearch(net, "me").block_order == "declared"
    assert SEARCHES["pn-andor"](net, "me").block_order == "declared"
    assert SEARCHES["pn-andor"](net, "me", block_order="best-first").block_order == "best-first"
    monkeypatch.setenv("DEEPDECK_BLOCK_ORDER", "best-first")
    assert AndOrSearch(net, "me").block_order == "best-first"
    monkeypatch.setenv("DEEPDECK_BLOCK_ORDER", "no such order")
    assert AndOrSearch(net, "me").block_order == "declared"


GUARANTEED: dict[str, tuple[Board, Board, float]] = {
    # two blockers for three attackers: the smallest one gets through
    "extra attackers": ({"Wurm": (WURM, 1), "Wolf": (WOLF, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 2)}, 1.0),
    # two fliers, one blocker that can block a flier: it takes the bigger one, the 2/2 gets through
    "evasion surplus": ({"Hawk": (creature("Hawk", 2, 2, "flying"), 1), "Eagle": (creature("Eagle", 3, 3, "flying"), 1),
                         "Wurm": (WURM, 1)}, {"Bat": (BAT, 1), "Bear": (BEAR, 2)}, 2.0),
    # menace takes both blockers: either the 4/4 with menace or the 5/5 gets through
    "menace": ({"Brute": (creature("Brute", 4, 4, "menace"), 1), "Wurm": (WURM, 1)}, {"Bear": (BEAR, 2)}, 4.0),
    # trample over the two blockers' toughness: 5 - 2 - 2
    "trample": ({"Trampler": (creature("Trampler", 5, 5, "trample"), 1)}, {"Bear": (BEAR, 2)}, 1.0),
    # nothing to block with
    "no blocker": ({"Wurm": (WURM, 1), "Pup": (PUP, 1)}, {}, 6.0),
}


@pytest.mark.parametrize("case", list(GUARANTEED))
def test_guaranteed_damage_is_what_gets_through_the_best_block(case: str) -> None:
    mine, theirs, damage = GUARANTEED[case]
    net, marking = at_blocks(mine, theirs)
    search = AndOrSearch(net, "me")
    assert search.guaranteed_damage(marking) == damage
    assert search.guaranteed_damage(marking, limit=0) is None or not theirs


def test_attacking_with_everything_reads_the_same_damage() -> None:
    mine, theirs, damage = GUARANTEED["extra attackers"]
    net, marking = setup(mine, theirs)
    search = AndOrSearch(net, "me")
    attack = search.all_out_attack(marking)
    assert attack is not None
    steps, at_their_blocks = attack
    assert [s.transition for s in steps] == ["attack:me:Pup", "attack:me:Wolf", "attack:me:Wurm",
                                             "pass:me:declareAttackers"]
    assert search.guaranteed_damage(at_their_blocks) == damage
    assert search.all_out_attack(at_their_blocks) is None  # no attack left to declare


def _with_salve(mine: Board, theirs: Board, life: int, read: str) -> tuple[Any, dict[str, float]]:
    """My attack, with one life for them to gain at any moment `read` holds a token."""
    net, marking = setup(mine, theirs)
    net.place("salt:opponent", "resource", "opponent", conserved=False)
    net.add(Transition("salve", "activate", "opponent", inputs=[("salt:opponent", const(1))],
                       reads=[(read, const(1))], outputs=[("lifeGained:opponent", const(1))]))
    return net, {**marking, "startLife:opponent": life, "salt:opponent": 1.0}


THREE = {"Wurm": (WURM, 1), "Ox": (OX, 1), "Elk": (creature("Elk", 5, 5), 1)}
"""Three 5/5s: against two blockers, five damage always gets through."""


@pytest.mark.parametrize("order", ["declared", "best-first"])
@pytest.mark.parametrize("cap", [4096, 2])
@pytest.mark.parametrize("read", ["phase:me:declareBlockers", "pair:me:Wurm:opponent:Bear"])
def test_a_block_they_may_follow_with_an_ability_is_searched(order: str, cap: int, read: str) -> None:
    # the search takes no block by itself: the verification meets them all, and on each one passing
    # wins while they still have the ability
    for life, wins in ((4, True), (5, False)):  # the life they gain saves them at 5
        net, marking = _with_salve(THREE, {"Bear": (BEAR, 1), "Pup": (PUP, 1)}, life, read)
        search = BLOCK_ORDERS[order](AndOrSearch(net, "me"))
        search.max_block_sets, search.verify_block_sets = 1, cap
        search._natural_block_sets = lambda *_: []  # type: ignore[method-assign]
        result = search.prove(marking, max_nodes=4000, max_seconds=30)
        assert (result.status == "proven") is wins and (result.verified is True) is wins
        assert not wins or "refused" not in result.verify


def test_a_refused_proof_says_why() -> None:
    net, marking = _with_salve(THREE, {"Bear": (BEAR, 1), "Pup": (PUP, 1)}, 4, "phase:me:declareBlockers")
    for name, value, reason in (("verify_walk_share", 0.0, "walkCap"), ("verify_passes", 0, "passes")):
        search = AndOrSearch(net, "me")
        search.max_block_sets, search.verify_block_sets = 1, 2
        search._natural_block_sets = lambda *_: []  # type: ignore[method-assign]
        search._gang_blocks = lambda *_: []  # type: ignore[method-assign]
        search._stopping_blocks = lambda *_: None  # type: ignore[method-assign]
        setattr(search, name, value)
        result = search.prove(marking, max_nodes=4000, max_seconds=30)
        assert result.status == "proven" and result.verified is False and result.verify["refused"] == reason
        agent = AdversarialPlannerAgent(Stub())
        agent._count_verify(result.verify)
        assert agent.counters[f"verify.refused.{reason}"] == 1
