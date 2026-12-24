"""Playbook v3.1: AND-OR search (proof numbers, expectimax), landmarks, targeted removal in the net."""

from __future__ import annotations

import asyncio
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples import net_adversary
from deepdeck_examples.effect_graph import adversarial
from deepdeck_examples.effect_graph.adversarial import (
    INF,
    PROPAGATE_CAP,
    AndOrSearch,
    Expectimax,
    Holdings,
    Landmarks,
    Node,
    at_least_one,
    plan_landmarks,
    verified_landmarks,
)
from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import Transition, build_petri_net, const, initial_marking
from deepdeck_examples.effect_graph.search import NetSearch, Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _drawn_as_shown
from deepdeck_learner.play_settings import playbook_variant, with_playbook_suffix

ME, THEM = "seat-1", "seat-2"


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


def damage_spell(name: str, amount: int, candidates: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": candidates, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": amount},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, BEAR = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Bear", 2, 2)
ZAP = damage_spell("Zap", 2, {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}})
BOLT = damage_spell("Bolt", 3, {"kind": "anyTarget"})


def position(mine: list[str], *, their_life: int = 5, hand: tuple[str, ...] = (), lands: int = 0,
             deck: tuple[dict[str, Any], ...] = (WURM, OX)) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([*deck, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": their_life})
    for name in hand:
        marking[f"hand:me:{name}"] = marking.get(f"hand:me:{name}", 0) + 1
        marking["hand:me"] = marking.get("hand:me", 0) + 1
    if lands:
        marking.update({"bf:me:Mountain": lands, "lands:me": lands})
    return net, marking


# -- the search -------------------------------------------------------------------------------------


def test_proof_numbers_prove_a_win_through_every_block() -> None:
    net, marking = position(["Wurm", "Ox"])
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert {"attack:me:Wurm", "attack:me:Ox"} <= set(mine)
    answered = {r["response"] for r in result.responses}
    assert {"opponent blocks Wurm with Bear", "opponent blocks Ox with Bear"} <= answered


def test_an_attack_that_pays_a_tax_taps_a_land_for_it() -> None:
    from dataclasses import replace

    from deepdeck_examples.effect_graph.petri import Lin

    net, marking = position(["Wurm"], lands=1)
    attack = net.transitions["attack:me:Wurm"]
    net.transitions[attack.id] = replace(attack, generic=("me", Lin(1.0)))  # {1} to attack
    search = AndOrSearch(net, "me")
    marking = net.settle({**marking, "phase:me:main1": 0, "phase:me:declareAttackers": 1, "attacks:me": 1})
    assert not net.enabled(marking, net.transitions[attack.id])  # nothing in the pool yet
    paid = [[s.transition for s in steps] for steps, _ in search.my_moves.moves(marking)
            if steps[-1].transition == attack.id]
    assert paid and all(net.transitions[t].kind == "mana" for t in paid[0][:-1]) and len(paid[0]) == 2


SLAY = damage_spell("Slay", 5, {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}})


def _against_slay(wurms: int) -> tuple[Any, dict[str, float]]:
    """My Wurms in main 1, the opponent at 5 life with Slay (5 damage to a creature) and a Mountain."""
    net = build_petri_net([WURM, MOUNTAIN], [BEAR, SLAY, MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Wurm": wurms, "creatures:me": wurms, "perms:me": wurms, "startLife:opponent": 5,
                    "hand:opponent:Slay": 1, "hand:opponent": 1, "bf:opponent:Mountain": 1, "lands:opponent": 1,
                    "perms:opponent": 1})
    return net, marking


@pytest.mark.parametrize(("wurms", "status"), [(1, "unproven"), (2, "proven")])
def test_a_reply_the_pruning_left_out_is_found_and_searched(wurms: int, status: str) -> None:
    # the filter misses their Slay (forced here): one Wurm "wins"; the verification adds the reply,
    # and the search resumed from it ends with no proof (one Wurm) or the real one (two Wurms)
    net, marking = _against_slay(wurms)
    pruned = AndOrSearch(net, "me")
    pruned.responses = lambda *_: []  # type: ignore[method-assign]
    pruned.verify_proofs = False
    assert pruned.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    search = AndOrSearch(net, "me")
    search.responses = lambda *_: []  # type: ignore[method-assign]
    result = search.prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == status and result.verify["added"] >= 1 and result.verify["resumed"] >= 1
    if status == "proven":
        assert result.verified is True
        assert any("Slay" in r["response"] for r in result.responses)


def test_a_block_the_natural_sets_miss_breaks_the_proof() -> None:
    # 10 power into 6 life and a Bear: with no block answer searched the attack "wins"; the block
    # that stops the most damage (read from the net) keeps them alive
    net, marking = position(["Wurm", "Ox"], their_life=6)
    search = AndOrSearch(net, "me")
    search.max_block_sets = 0
    search._natural_block_sets = lambda *_: []  # type: ignore[method-assign]
    search.verify_proofs = False
    assert search.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    search.verify_proofs = True
    assert search.prove(marking, max_nodes=2000, max_seconds=10).status == "unproven"  # (no win this turn)


def test_a_proof_through_every_reply_is_verified_in_one_pass() -> None:
    net, marking = position(["Wurm", "Ox"])
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven" and result.verified is True
    assert result.verify["passes"] == 1 and result.verify["added"] == 0


def test_proof_numbers_disprove_the_attack_a_block_stops_that_a_star_calls_lethal() -> None:
    net, marking = position(["Wurm"])
    assert NetSearch(net, "me").search(marking, max_nodes=500, max_seconds=10).status == "found"  # passive opponent
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "unproven"  # (no win this turn)


def test_a_removal_spell_read_from_the_ir_clears_the_blocker() -> None:
    net, marking = position(["Wurm"], hand=("Zap",), lands=1, deck=(WURM, ZAP))
    assert "cast:me:Zap@Bear" in net.transitions
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    assert any(s.transition == "cast:me:Zap@Bear" for steps, side in result.line for s in steps)


def test_damage_to_any_target_hits_the_player_or_a_creature_not_both() -> None:
    net, marking = position([], their_life=3, hand=("Bolt",), lands=1, deck=(BOLT,))
    face, kill = net.transitions["cast:me:Bolt"], net.transitions["cast:me:Bolt@Bear"]
    assert any(p == "lifeLost:opponent" for p, _ in face.outputs)
    assert not any(p == "lifeLost:opponent" for p, _ in kill.outputs)
    assert any(p == "bf:opponent:Bear" for p, _ in kill.inputs)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"


def test_indexed_moves_and_responses_are_the_full_scans() -> None:
    net, marking = position(["Wurm", "Ox"], hand=("Zap", "Bolt"), lands=2, deck=(WURM, OX, ZAP, BOLT))
    search = AndOrSearch(net, "me")
    for mover in (search.my_moves, search.all_my_moves, search.their_moves):
        for forced in (True, False):
            indexed = mover.moves(marking, forced=forced)
            scanned = mover.moves(marking, choices=mover.choices, forced=forced)  # every choice, in order
            assert [steps for steps, _ in indexed] == [steps for steps, _ in scanned]
    node = Node(net.settle(marking), mine=False, blocks_ok=True)
    landmarks = search.landmarks_at(node.marking)
    plan = frozenset(search.h(node.marking, theirs=True).plan)
    full = [t for t in search.their_moves.choices
            if not (t.kind == "block" and not node.blocks_ok) and t.kind != "attack"
            and (t.id in plan or landmarks.touched_by(t))]
    assert full and search.responses(node, landmarks, plan) == full


def test_a_settled_marking_is_cached_and_handed_out_as_a_copy() -> None:
    net, marking = position(["Wurm"])
    mover = AndOrSearch(net, "me").my_moves
    first = mover.settle(marking)
    first["lifeLost:opponent"] = 99.0
    assert mover.settle(marking) == net.settle(marking)


def test_a_search_resumed_on_a_position_of_its_tree_goes_on_from_that_node() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    first = search.prove(marking, max_nodes=1, max_seconds=10, resume=True)
    assert first.status == "budget" and not search.resumed
    move = AndOrSearch.most_proving_move(first.root)
    assert move is not None
    steps, child = move
    assert child.pn == min(c.pn for _, c in first.root.children if not c.disproven)
    tied = [c for _, c in first.root.children if not c.disproven and c.pn == child.pn]
    distance = [float("inf") if c.h_me is None else c.h_me for c in (child, *tied)]
    assert distance[0] == min(distance)
    table = search._table
    second = search.prove(marking, max_nodes=3, max_seconds=10, resume=True)  # the same position
    assert search.resumed and search._table is table and second.root is first.root
    later = next(c for _, a in first.root.children for _, c in a.children or [] if c.mine and c.evaluated)
    third = search.prove(later.marking, max_nodes=1000, max_seconds=10, resume=True)  # a node of its tree
    assert search.resumed and search._table is table and third.root is later
    child = later
    second = third
    again = search.prove(child.marking, max_nodes=1000, max_seconds=10)  # resume off: a new tree
    assert not search.resumed and again.status == second.status
    search.ban({steps[-1].transition})  # other banned moves: another tree
    search.prove(child.marking, max_nodes=10, max_seconds=10, resume=True)
    assert not search.resumed


def test_the_table_key_leaves_out_places_no_outcome_reads() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    dead = search._dead()
    assert {"storm:me", "creaturesDied:opponent", "gy:me:Wurm"} <= dead  # written, never read
    assert not {"bf:me:Wurm", "atk:me:Wurm", "Victory:me", "Alive:opponent", "phase:me:main1"} & dead
    counted = Node({**marking, "storm:me": 3, "creaturesDied:opponent": 1}, mine=True)
    assert search._key(counted) == search._key(Node(dict(marking), mine=True))  # one node
    assert search._key(Node({**marking, "bf:me:Wurm": 2}, mine=True)) != search._key(Node(dict(marking), mine=True))
    assert search.prove(counted.marking, max_nodes=2000, max_seconds=10).status == "proven"
    whole = AndOrSearch(net, "me")
    whole.dead_keys = False
    assert whole._key(counted) != whole._key(Node(dict(marking), mine=True))


def test_carry_tree_plays_the_most_proving_move_when_the_budget_runs_out() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, pns_nodes=1, first_pns_ms=10000, pns_ms=10000, carry_tree=True,
                                   play_most_proving=True)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    response = asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    assert response.action_id in {"attack:w1", "attack:o1", "finish"}
    assert agent.counters["pns.budget"] == 1 and agent.counters["pns.carried"] == 1
    assert agent.counters["fallback"] == 0
    explanation = agent.last_decision_explanation or {}
    assert "no proof yet" in str(explanation["reason"])
    assert explanation["netPlan"]["proof"] == "mostProving"  # type: ignore[index]


def test_carry_tree_alone_falls_back_on_a_budget_and_resumes_the_next_search() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, pns_nodes=1, first_pns_ms=10000, pns_ms=10000, expectimax_ms=500,
                                    carry_tree=True)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    for _ in range(2):  # the same position again: a node of the kept tree (its root)
        asyncio.run(agent.make_decision(decision("priority", "precombatMain", options, mine)))
    assert agent.counters["pns.budget"] == 2 and agent.counters["pns.carried"] == 0
    assert agent.counters["pns.resumed"] == 1 and stub.calls >= 2


def test_a_full_evaluation_cache_starts_over_without_losing_the_new_entry(monkeypatch: Any) -> None:
    monkeypatch.setattr("deepdeck_examples.effect_graph.search_state.H_CACHE", 2)
    net, marking = position(["Wurm"])
    search = AndOrSearch(net, "me")
    for life in (3, 4, 5, 6):
        assert search.h({**marking, "startLife:opponent": life}).h is not None
    assert len(search._h) <= 2 and search.evaluations == 4


def test_an_opponent_who_lost_is_a_win_without_the_claim_move() -> None:
    net, marking = position([], their_life=3, hand=("Bolt",), lands=1, deck=(BOLT,))
    search = AndOrSearch(net, "me")
    lost = {**marking, "Lost:opponent": 1.0}
    assert search.terminal(lost, horizon=True) == "win"
    assert search.terminal({**lost, "Lost:me": 1.0}, horizon=True) == "loss"
    search.ban(["claim:me"])  # the Engine ends the game at 0 life: no move needed after the hit
    result = search.prove(marking, max_nodes=200, max_seconds=10)
    assert result.status == "proven"
    assert "cast:me:Bolt" in [s.transition for steps, side in result.line if side == "me" for s in steps]


def test_an_opponent_node_starts_at_my_distance_to_the_win_like_mine() -> None:
    net, marking = position(["Wurm"], their_life=20)
    search = AndOrSearch(net, "me")
    h = search.h(net.settle(marking)).h
    assert h > 1
    for mine in (True, False):
        node = Node(net.settle(marking), mine=mine)
        search._init(node, True)
        assert (node.pn, node.dn) == (h, 1.0)


def _link(parent: Node, *children: Node) -> None:
    parent.evaluated = True
    parent.children = [((), child) for child in children]
    for child in children:
        child.evaluated = True
        child.parents.append(parent)


def test_a_shared_position_passes_its_new_numbers_to_every_parent() -> None:
    net, marking = position(["Wurm"], their_life=20)
    search = AndOrSearch(net, "me")
    search.propagated = 0
    # one position reached by two move orders: two opponent nodes share it as a child
    root = Node({}, mine=True)
    first, second = Node({}, mine=False), Node({}, mine=False)
    shared, other = Node({}, mine=True, pn=5.0, dn=1.0), Node({}, mine=True, pn=5.0, dn=1.0)
    _link(root, first, second)
    _link(first, shared, other)
    _link(second, shared)
    for node in (first, second, root):
        AndOrSearch._update(node)
    assert (second.pn, root.pn) == (5.0, 5.0)
    shared.pn, shared.dn = 0.0, float("inf")  # proven through the first order
    search._propagate(shared)
    assert second.proven and root.proven  # the second order was not on the path, it is known too
    assert first.pn == 5.0  # its other answer is still open


def test_passing_numbers_up_a_cycle_ends() -> None:
    net, marking = position(["Wurm"], their_life=20)
    search = AndOrSearch(net, "me")
    search.propagated = 0
    a, b = Node({}, mine=False), Node({}, mine=False)
    leaf = Node({}, mine=True, pn=2.0, dn=1.0)
    _link(a, b, leaf)
    _link(b, a)
    search._propagate(leaf)  # each sum feeds the other: the cap stops it
    assert search.propagated == PROPAGATE_CAP


def test_a_move_that_ends_the_game_is_known_when_its_parent_is_expanded() -> None:
    net, marking = position([], their_life=3, hand=("Bolt",), lands=1, deck=(BOLT,))
    result = AndOrSearch(net, "me").prove(marking, max_nodes=1, max_seconds=10)
    assert result.status == "proven" and result.nodes == 1  # the root's expansion sees the win


def test_expectimax_values_each_move_as_a_probability_of_winning() -> None:
    net, marking = position(["Wurm"], their_life=20)
    result = Expectimax(AndOrSearch(net, "me")).run(marking, depth=2, max_seconds=10)
    assert result.mode == "expectimax" and result.moves and result.value is not None
    assert all(0.0 <= m["value"] <= 1.0 for m in result.moves)
    assert result.moves == sorted(result.moves, key=lambda m: -m["value"])
    assert result.h_opp_ms  # h_opp is read (to prune and rank), not the score


def test_a_sure_win_is_worth_one_and_beats_every_other_move() -> None:
    net, marking = position(["Wurm", "Ox"])
    result = Expectimax(AndOrSearch(net, "me")).run(marking, depth=12, max_seconds=30, max_nodes=40000)
    assert result.value == 1.0


def test_hypergeometric_chance_of_holding_a_card() -> None:
    assert at_least_one(40, 4, 0) == 0.0 and at_least_one(40, 0, 7) == 0.0
    assert at_least_one(10, 1, 10) == 1.0
    assert abs(at_least_one(40, 4, 1) - 0.1) < 1e-9
    assert abs(at_least_one(40, 4, 7) - (1 - (36 * 35 * 34 * 33 * 32 * 31 * 30) / (40 * 39 * 38 * 37 * 36 * 35 * 34))) < 1e-9


ZAP_THEM = damage_spell("Zap", 3, {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}})


def answer_position() -> tuple[Any, dict[str, float]]:
    """My Bear attacks a player at 2 life; the opponent may hold Zap (3 damage to a creature)."""
    net = build_petri_net([BEAR, MOUNTAIN], [ZAP_THEM, MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "startLife:opponent": 2,
                    "bf:opponent:Mountain": 1, "lands:opponent": 1, "hand:opponent": 1})
    return net, marking


def test_a_hidden_answer_weighs_by_the_chance_the_opponent_holds_it() -> None:
    net, marking = answer_position()
    assert "cast:opponent:Zap@Bear" in net.transitions
    values = {}
    for copies in (0.0, 1.0, 4.0):
        search = AndOrSearch(net, "me")
        search.holdings = Holdings({"Zap": copies}, unseen=8, hand=1)
        values[copies] = Expectimax(search).run(marking, depth=12, max_seconds=30, max_nodes=40000).value
    assert values[0.0] == 1.0  # nothing it can hold stops the Bear
    assert values[1.0] is not None and values[4.0] is not None
    assert 1.0 > values[1.0] > values[4.0]  # P(holds Zap) = 1/8, then 1/2


def test_an_answer_it_cannot_pay_for_has_no_weight() -> None:
    net, marking = answer_position()
    marking["bf:opponent:Mountain"] = 0
    search = AndOrSearch(net, "me")
    search.holdings = Holdings({"Zap": 4.0}, unseen=8, hand=1)
    node = Node(net.settle(marking), mine=False)
    assert Expectimax(search).hypotheses(node, search.landmarks_at(node.marking), frozenset()) == []


@pytest.mark.skipif(not adversarial.__file__.endswith(".py"), reason="replaces a method: pure Python only")
def test_a_draw_is_a_chance_node_weighted_by_the_library() -> None:
    net = build_petri_net([WURM, OX, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"lib:me": 4, "lib:me:Wurm": 1, "lib:me:Mountain": 3, "drawReq:me": 1})
    search = AndOrSearch(net, "me")
    ex = Expectimax(search)
    ex.root_marking = marking
    draws = [(steps, child) for steps, child in search.my_children(Node(marking, mine=True))
             if net.transitions[steps[0].transition].kind == "draw"]
    assert {net.transitions[steps[0].transition].card for steps, _ in draws} == {"Wurm", "Mountain"}
    seen: list[float] = []
    ex._value = lambda node, depth, plan, state: (seen.append(node.marking.get("hand:me:Wurm", 0.0)) or  # type: ignore[method-assign]
                                                  (node.marking.get("hand:me:Wurm", 0.0), None))
    assert abs(ex._chance(draws, 1, frozenset(), {}) - 0.25) < 1e-9


def drawing(library: dict[str, int], *, seen: int = 0) -> tuple[Any, dict[str, float]]:
    """No creature, one Mountain, the opponent at 3, a draw pending from `library`: only Bolt wins."""
    net, marking = position([], their_life=3, lands=1, deck=(WURM, BOLT))
    marking.update({"drawReq:me": 1, "lib:me": sum(library.values()), "libSeen:me": seen,
                    **{f"lib:me:{name}": n for name, n in library.items()}})
    return net, marking


def test_a_draw_i_do_not_choose_is_proven_only_when_every_card_wins() -> None:
    net, marking = drawing({"Bolt": 1, "Mountain": 3})
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "unproven"  # a Mountain may come: no win this turn (a later one may)
    net, marking = drawing({"Bolt": 1, "Mountain": 3}, seen=4)  # the whole library seen and ordered
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    assert "draw:me:Bolt" in [s.transition for steps, side in result.line if side == "me" for s in steps]
    net, marking = drawing({"Bolt": 2})  # one card name left: no choice to make
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"


def test_a_draw_chance_node_holds_every_card_as_an_outcome() -> None:
    net, marking = drawing({"Bolt": 1, "Mountain": 3})
    search = AndOrSearch(net, "me")
    root = Node(net.settle(marking), mine=True)
    chance = [c for _, c in search._chance(root, search.my_children(root)) if c.outcomes is not None]
    assert len(chance) == 1 and not chance[0].mine
    assert {net.transitions[s[-1].transition].card for s, _ in chance[0].outcomes or []} == {"Bolt", "Mountain"}


def test_a_pending_draw_takes_the_cards_the_engine_shows_and_only_those() -> None:
    net, marking = drawing({"Bolt": 1, "Mountain": 3})
    drawn = _drawn_as_shown(net, "me", marking, {"hand:me:Bolt": 1.0})
    assert drawn is not None and drawn["hand:me:Bolt"] == 1 and drawn.get("drawReq:me", 0) == 0
    assert drawn.get("lib:me:Bolt", 0) == 0 and drawn["lib:me:Mountain"] == 3
    assert _drawn_as_shown(net, "me", marking, {"hand:me:Bolt": 0.0}) is None  # nothing more shown
    assert _drawn_as_shown(net, "me", marking, {"hand:me:Wurm": 1.0}) is None  # not in the library
    twice = _drawn_as_shown(net, "me", marking, {"hand:me:Mountain": 2.0})  # one draw pending: one card
    assert twice is not None and twice["hand:me:Mountain"] == 1
    assert _drawn_as_shown(net, "me", {**marking, "drawReq:me": 0}, {"hand:me:Bolt": 1.0}) is None


# -- landmarks ------------------------------------------------------------------------------------


def test_plan_landmarks_hold_what_the_relaxed_plan_uses() -> None:
    net, marking = position(["Wurm"])
    search = AndOrSearch(net, "me")
    landmarks = plan_landmarks(search.me, search.h(marking))
    assert {"bf:me:Wurm", "atk:me:Wurm"} <= landmarks.places
    block = net.transitions["block:me:Wurm:opponent:Bear"]
    assert landmarks.touched_by(block)  # a block takes the attacker my plan uses
    idle = Transition("idle", "activate", "opponent", outputs=[("gy:opponent", const(1))])
    assert not landmarks.touched_by(idle)
    gain = Transition("gain", "activate", "opponent", outputs=[("lifeGained:opponent", const(3))])
    assert landmarks.touched_by(gain)  # it raises the threshold of my plan's loss


def test_a_verified_landmark_is_a_token_no_other_route_replaces() -> None:
    net, marking = position(["Wurm"])
    search = AndOrSearch(net, "me")
    assert "bf:me:Wurm" in verified_landmarks(search.me, marking, plan_landmarks(search.me, search.h(marking)).places)
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    strict = verified_landmarks(search.me, marking, plan_landmarks(search.me, search.h(marking)).places)
    assert "bf:me:Wurm" not in strict and "bf:me:Ox" not in strict  # either one wins alone
    assert not Landmarks().touched_by(net.transitions["block:me:Wurm:opponent:Bear"])


# -- the agent ------------------------------------------------------------------------------------


class Stub(Agent):
    """Playbook v2's place: the first legal action."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        self.calls += 1
        self.last_decision_explanation = {"kind": "priority", "reason": "stub"}
        return decision.actions[0]


def card(instance: str, definition: dict[str, Any], controller: str, tapped: bool = False) -> dict[str, Any]:
    return {"instanceId": instance, "controller": controller, "tapped": tapped, "summoningSick": False,
            "definition": {k: definition[k] for k in ("name", "typeLine", "power", "toughness", "rules")}}


def observation(step: str, mine: list[dict[str, Any]], attackers: list[str] = ()) -> dict[str, Any]:
    return {"turnNumber": 3, "step": step, "activePlayer": 0,
            "combat": {"attackers": [{"attackerId": a} for a in attackers]},
            "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": mine,
                         "graveyard": [], "landPlaysRemaining": 0},
                        {"id": THEM, "life": 5, "libraryCount": 40, "handCount": 0,
                         "battlefield": [card("b1", BEAR, THEM)], "graveyard": []}]}


def decision(kind: str, step: str, options: list[dict[str, Any]], mine: list[dict[str, Any]],
             attackers: list[str] = ()) -> Decision:
    raw = {"id": "d", "kind": kind, "options": options, "playerId": ME}
    return Decision("d", ME, raw, Game(observation(step, mine, attackers), ME))


def attack(instance: str, name: str) -> dict[str, Any]:
    return {"id": f"attack:{instance}", "kind": "declareAttacker", "label": f"Attack with {name}",
            "cardInstanceId": instance, "attackerId": instance, "targets": {"defender": {"player": {"playerId": THEM}}}}


FINISH = {"id": "finish", "kind": "finishAttackers", "label": "Finish declaring attackers"}


def test_v31_declares_a_proven_attack_and_says_which_responses_it_survives() -> None:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=10000, pns_ms=10000)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    first = asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    assert first.action_id in {"attack:w1", "attack:o1"}
    explanation = agent.last_decision_explanation or {}
    assert "against every response considered" in str(explanation["reason"])
    assert "if they blocks" in str(explanation["reason"]) or "Bear" in str(explanation["reason"])
    assert explanation["netPlan"]["proof"] == "proven"  # type: ignore[index]
    assert explanation["proofVerified"] is True  # the bench counts a win only from a verified proof
    assert explanation["netPlan"]["proofVerified"] is True  # type: ignore[index]
    other = "attack:o1" if first.action_id == "attack:w1" else "attack:w1"
    second = asyncio.run(agent.make_decision(decision(
        "attackers", "declareAttackers", [attack(other[7:], "Ox" if other == "attack:o1" else "Wurm"), FINISH],
        mine, [first.action_id[7:]])))
    assert second.action_id == other
    assert (agent.last_decision_explanation or {})["proofVerified"] is True  # the line followed
    assert agent.counters["pns.proven"] == 1 and agent.counters["fallback"] == 0


def test_v31_keeps_playbook_v2_when_nothing_is_proven_and_values_its_move() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=2000, pns_ms=2000, expectimax_ms=2000)
    agent.use_deck([{**WURM, "quantity": 1}])
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    response = asyncio.run(agent.make_decision(decision("priority", "precombatMain", options, [card("w1", WURM, ME)])))
    assert response.action_id == "pass" and stub.calls == 1
    # no win this turn, a later one may: no proof of the loss (`UNPROVEN`), handled as a budget
    assert agent.counters["pns.unproven"] == 1 and agent.counters["veto.kept"] == 1
    assert agent.counters["disproof.source.horizon"] >= 1
    plan = (agent.last_decision_explanation or {})["netPlan"]
    assert (agent.last_decision_explanation or {})["proofVerified"] is None  # no proof used
    assert plan["fallback"] == "budget" and plan["expectimax"]["mode"] == "expectimax"  # type: ignore[index]
    assert "Playbook v2's choice stands: expected P(win)" in plan["reason"]  # type: ignore[index]
    summary = agent.summary()
    assert summary["hOppMs"]["n"] > 0 and summary["model"] == "net-andor/v2"
    assert summary["expectimaxMs"]["n"] == 1


def test_a_decision_says_how_long_each_phase_took() -> None:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=10000, pns_ms=10000)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    plan = (agent.last_decision_explanation or {})["netPlan"]
    assert plan["proof"] == "proven"  # type: ignore[index]
    phases, total = plan["phases"], plan["decisionMs"]  # type: ignore[index]
    assert {"marking", "buildNet", "prune", "searchObject", "prepare", "banRefused", "pns", "baseline",
            "proofLine", "other"} <= set(phases)
    assert all(isinstance(ms, float) and ms >= 0 for ms in phases.values())
    assert sum(phases.values()) <= total + 1e-6
    assert plan["phaseNotes"] == {"buildNet": "built", "prune": "built", "searchObject": "built"}  # type: ignore[index]
    assert agent.summary()["phaseMs"]["pns"]["n"] == 1


def test_with_the_opponents_ability_on_the_stack_and_no_line_the_answer_is_to_pass() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=2000, pns_ms=2000, expectimax_ms=2000)
    agent.use_deck([{**WURM, "quantity": 1}])
    options = [{"id": "act", "kind": "activateAbility", "cardInstanceId": "w1", "label": "Sacrifice Wurm"},
               {"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    asked = decision("priority", "precombatMain", options, [card("w1", WURM, ME)])
    asked.game.raw["stack"] = [{"id": "s1", "kind": "ability", "controller": THEM, "sourceCardId": "b1"}]
    assert agent._line is None
    response = asyncio.run(agent.make_decision(asked))
    assert response.action_id == "pass" and stub.calls == 0  # Playbook v2 (the first action) is not asked
    assert agent.counters["stack.theirs"] == 1


def test_the_v31_seat_variant_is_named() -> None:
    assert playbook_variant("v3.1") == "v3.1"
    assert with_playbook_suffix("Tempo", "v3.1") == "Tempo · Playbook v3.1"
    assert with_playbook_suffix("Tempo · Playbook v3.1", "v3.1") == "Tempo · Playbook v3.1"
    assert with_playbook_suffix("Tempo · Playbook v3.1", "v3") == "Tempo · Playbook v3.1 · Playbook v3"


def test_after_a_line_mismatch_the_net_is_not_trusted_until_the_next_turn() -> None:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=10000, pns_ms=10000, expectimax_ms=2000)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    assert agent.counters["pns.proven"] == 1
    passing = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    # the Engine's position is not one the proof foresaw (the Ox is gone): the line is dropped
    asyncio.run(agent.make_decision(decision("priority", "precombatMain", passing, [card("w1", WURM, ME)])))
    assert agent.counters["line.mismatch"] == 1
    plan = (agent.last_decision_explanation or {})["netPlan"]
    assert plan["distrust"]["turn"] == 3 and "rest of this turn" in plan["distrustReason"]  # type: ignore[index]
    # the comparator names where the Engine left the line: the Ox the proof still had
    quantities = {d["quantity"] for d in plan["distrust"]["divergences"]}  # type: ignore[index]
    assert "bf:me:Ox" in quantities and agent.summary()["divergences"]
    # same turn: no proof search, Playbook v2 under the veto
    proofs = agent.counters["pns.proven"] + agent.counters["pns.disproven"] + agent.counters["pns.unproven"] \
        + agent.counters["pns.budget"]
    asyncio.run(agent.make_decision(decision("priority", "precombatMain", passing, [card("w1", WURM, ME)])))
    assert agent.counters["search.distrust"] == 1
    assert agent.counters["pns.proven"] + agent.counters["pns.disproven"] + agent.counters["pns.unproven"] \
        + agent.counters["pns.budget"] == proofs
    # next turn: the net is searched again
    later = decision("priority", "precombatMain", passing, [card("w1", WURM, ME)])
    later.game.raw["turnNumber"] = 5
    asyncio.run(agent.make_decision(Decision("d", ME, later.raw, Game(later.game.raw, ME))))
    assert agent.counters["pns.proven"] + agent.counters["pns.disproven"] + agent.counters["pns.unproven"] \
        + agent.counters["pns.budget"] == proofs + 1


def test_the_player_an_action_targets_is_read_from_its_decisions() -> None:
    from deepdeck_examples.net_adversary import _target_players

    decisions = {"manaPayment": [{"sourceId": "p1:swamp"}], "targetDamageable": [{"player": {"playerId": "p1"}}]}
    assert _target_players(decisions) == {"p1"}
    assert _target_players({"targetPermanent": {"permanent": {"instanceId": "p2:bear"}}}) == set()


def test_a_spell_granting_an_ability_targets_the_creature_of_mine_the_plan_chose() -> None:
    from test_effect_graph_petri_granted import BEAR, LESSON, WOLF

    from deepdeck_examples.effect_graph.search import Step

    net = build_petri_net([LESSON] * 10 + [BEAR] * 10, [WOLF] * 10 + [BEAR] * 10)
    mine = {"instanceId": "b1", "controller": ME, "owner": ME, "definition": BEAR}
    theirs = {"instanceId": "b2", "controller": THEM, "owner": THEM, "definition": BEAR}
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "l1", "definition": LESSON}],
                        "battlefield": [mine], "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [theirs],
                        "graveyard": []}]}
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "l1", "label": "Cast Lesson from hand",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("b2", "b1")]
    decision_ = Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Lesson@granted:Bear"))] == ["cast-b1"]


def _fling() -> dict[str, Any]:
    """Zap with a sacrifice as an additional cost (a creature of mine, chosen on casting)."""
    rule = ZAP["rules"][0]
    sacrifice = {"id": "additionalCostPermanent", "kind": "chooseObjects",
                 "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": {"kind": "self"}},
                                "where": {"kind": "cardTypeContains", "value": "Creature"}},
                 "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}}}
    declaration = {**rule["declaration"], "decisions": [*rule["declaration"]["decisions"], sacrifice],
                   "additionalCosts": [{"kind": "sacrificePermanent",
                                        "permanent": {"id": "additionalCostPermanent", "kind": "chosenObject"}}]}
    return {**ZAP, "name": "Fling", "rules": [{**rule, "declaration": declaration}]}


def _fling_decision(fling: dict[str, Any], pairs: list[tuple[str, str]]) -> Decision:
    """Fling in hand, Wurm and Ox on my battlefield, their Bear: one cast option per (target, sacrificed)."""
    cards = {"w1": ("Wurm", WURM, ME), "o1": ("Ox", OX, ME), "b2": ("Bear", BEAR, THEM)}

    def card(i: str) -> dict[str, Any]:
        return {"instanceId": i, "controller": cards[i][2], "owner": cards[i][2], "definition": cards[i][1]}

    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "f1", "definition": fling}],
                        "battlefield": [card("w1"), card("o1")], "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [card("b2")],
                        "graveyard": []}]}
    options = [{"id": f"cast-{target}-{sacrificed}", "kind": "castSpell", "cardInstanceId": "f1",
                "label": "Cast Fling from hand",
                "decisions": {"additionalCostPermanent": [{"permanent": {"instanceId": sacrificed}}],
                              "targetPermanent": [{"permanent": {"instanceId": target}}]}}
               for target, sacrificed in pairs]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))


def test_the_engine_option_sacrifices_the_permanent_the_plan_sacrifices() -> None:
    from deepdeck_examples.effect_graph.search import Step

    fling = _fling()
    net = build_petri_net([fling, WURM, OX, MOUNTAIN], [BEAR])
    agent = AdversarialPlannerAgent(Stub())
    step = Step("cast:me:Fling@Bear~Wurm")
    decision_ = _fling_decision(fling, [("b2", "o1"), ("b2", "w1"), ("o1", "w1")])
    assert [a.id for a in agent._matching(decision_, net, step)] == ["cast-b2-w1"]
    # no option sacrifices the Wurm: a mismatch, not another sacrifice
    decision_ = _fling_decision(fling, [("b2", "o1")])
    assert agent._matching(decision_, net, step) == []
    assert agent.counters["line.sacrificeMismatch"] == 1


def test_the_sacrifice_that_pays_for_an_ability_is_named_among_its_own_costs() -> None:
    chosen = {"kind": "chosenObject", "id": "activationCostPermanent0"}
    rules = [{"kind": "activatedAbility", "costs": [{"kind": "tap", "object": chosen}]},
             {"kind": "activatedAbility", "costs": [{"kind": "sacrificePermanent", "permanent": chosen}]}]
    altar = SimpleNamespace(definition={"rules": rules})

    def keys(index: int | None) -> set[str]:
        decisions = {} if index is None else {"abilityRuleIndex": index}
        return net_adversary._sacrifice_keys(altar, SimpleNamespace(raw={"decisions": decisions}))  # type: ignore[arg-type]

    assert keys(1) == {"activationCostPermanent0"}
    assert keys(0) == set() == keys(None)  # another ability taps what it chooses, under the same id


def test_of_two_copies_the_engine_option_sacrifices_the_one_in_the_planned_state() -> None:
    from deepdeck_examples.effect_graph.search import Step

    fling = _fling()
    net = build_petri_net([fling, WURM, WURM, OX, MOUNTAIN], [BEAR])
    decision_ = _fling_decision(fling, [("b2", "w1"), ("b2", "w2")])
    raw = decision_.game.raw
    # two copies of one card: w1 attacking (tapped), w2 untapped and summoning sick
    raw["players"][0]["battlefield"] = [
        {"instanceId": "w1", "controller": ME, "owner": ME, "tapped": True, "summoningSick": False, "definition": WURM},
        {"instanceId": "w2", "controller": ME, "owner": ME, "tapped": False, "summoningSick": True, "definition": WURM}]
    raw["step"] = "declareBlockers"
    raw["combat"] = {"attackers": [{"attackerId": "w1"}]}
    agent = AdversarialPlannerAgent(Stub())
    # the plan sacrifices the summoning-sick copy: the option that sacrifices that one
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Fling@Bear~Wurm@new"))] == ["cast-b2-w2"]
    # the plan sacrifices the attacking copy: the option that sacrifices that one
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Fling@Bear~Wurm@atk"))] == ["cast-b2-w1"]
    assert agent.counters["line.sacrificeState"] == 0
    # no copy in the planned state (none ready and untapped): every option of the card, counted
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Fling@Bear~Wurm"))] == ["cast-b2-w1", "cast-b2-w2"]
    assert agent.counters["line.sacrificeState"] == 1


def _line_to(net: Any, changes: dict[str, float]) -> tuple[Node, Node, dict[str, Any]]:
    """A proven line: the root, my move, the opponent's pass, a node with `changes` applied."""
    from deepdeck_examples.effect_graph.search import Step

    _, marking = position(["Wurm", "Ox"])
    root = Node(net.settle(marking), mine=True, pn=0.0, evaluated=True)
    later = Node({**root.marking, **changes}, mine=True, pn=0.0, evaluated=True, children=[])
    answer = Node(dict(later.marking), mine=False, pn=0.0, evaluated=True, children=[((), later)])
    root.children = [((Step("act:me:Ox:0"),), answer)]
    line = {"root": root, "node": root, "baseline": (view(net, root.marking), view(net, root.marking))}
    return root, later, line


def test_a_card_exiled_unnamed_is_not_compared_by_name() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm", "Ox"])
    for name in ("Rock", "Heap"):
        net.place(f"gy:me:{name}", "card", "me")
    _with(net, Transition("delve:me:spare?", "delve", "me", None, "exile", provenance={"leavesNames": ["Heap"]}))
    agent = AdversarialPlannerAgent(Stub())
    engine = decision("priority", "precombatMain", [], [])
    # the net exiled one of the two cards and does not know it was the Rock
    root, later, line = _line_to(net, {"gy:me": 1.0, "gy:me:Rock": 1.0, "gy:me:Heap": 1.0, "exile:me": 1.0})
    root.children = [((Step("delve:me:spare?"),), root.children[0][1])]
    seen = {key: value for key, value in view(net, later.marking).items() if key != "gy:me:Rock"}
    agent._observed = lambda net_, decision_, marking_: seen  # type: ignore[method-assign]
    node, _ = agent._follow(AndOrSearch(net, "me"), line, engine, root.marking)
    assert node is later
    seen.pop("gy:me:Heap")  # a card with a use there is exiled by name: its count must agree
    node, divergences = agent._follow(AndOrSearch(net, "me"), line, engine, root.marking)
    assert node is None and "gy:me:Heap" in {d.quantity for d in divergences}


def test_a_favourable_match_is_refused_when_the_node_assumes_a_keyword_the_view_folds() -> None:
    net, _ = position(["Wurm", "Ox"])
    agent = AdversarialPlannerAgent(Stub())
    search = AndOrSearch(net, "me")
    tapped = {"bf:me:Ox": 0.0, "tapped:me:Ox": 1.0}  # the node's Ox is tapped, the Engine's is not
    root, later, line = _line_to(net, tapped)
    agent._observed = lambda net_, decision_, marking_: view(net, root.marking)  # type: ignore[method-assign]
    engine = decision("priority", "precombatMain", [], [])
    node, _ = agent._follow(search, line, engine, root.marking)
    assert node is later  # only a favourable difference: the deeper node is accepted
    flying = {**tapped, "bf:me:Wurm": 0.0, "bf:me:Wurm+flying": 1.0}  # and the Wurm gained flying
    root, later, line = _line_to(net, flying)
    agent._observed = lambda net_, decision_, marking_: view(net, root.marking)  # type: ignore[method-assign]
    assert view(net, later.marking)["bf:me:Wurm"] == 1  # the view folds the derived kind away
    node, _ = agent._follow(search, line, engine, root.marking)
    assert node is root  # the Engine has not made the move: only the exact match counts



def test_the_line_goes_on_in_the_branch_of_the_block_the_engine_shows() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm", "Ox"])
    for attacker in ("Wurm", "Ox"):
        net.pairs[net.place(f"pair:me:{attacker}:opponent:Bear", "combat", "me")] = ("me", attacker)
    _, marking = position(["Wurm", "Ox"])
    root = Node(net.settle(marking), mine=True, pn=0.0, evaluated=True)
    after: dict[str, Node] = {}
    for blocked, free in (("Wurm", "Ox"), ("Ox", "Wurm")):  # the same counts: two attackers, one blocker
        after[blocked] = Node({**root.marking, "bf:me:Wurm": 0.0, "bf:me:Ox": 0.0, "bf:opponent:Bear": 0.0,
                               f"pair:me:{blocked}:opponent:Bear": 1.0, f"atk:me:{free}": 1.0,
                               "blocking:opponent:Bear": 1.0}, mine=True, pn=0.0, evaluated=True, children=[])
    assert view(net, after["Wurm"].marking) == view(net, after["Ox"].marking)
    answer = Node(dict(root.marking), mine=False, pn=0.0, evaluated=True,
                  children=[((Step(f"block:opponent:Bear@{a}"),), after[a]) for a in ("Wurm", "Ox")])
    root.children = [((Step("attack:me:Wurm"), Step("attack:me:Ox")), answer)]
    search = AndOrSearch(net, "me")
    agent = AdversarialPlannerAgent(Stub())
    agent._observed = lambda net_, decision_, marking_: view(net, after["Wurm"].marking)  # type: ignore[method-assign]
    for blocked, instance in (("Wurm", "w1"), ("Ox", "o1")):
        line = {"root": root, "node": root, "baseline": (view(net, root.marking), view(net, root.marking))}
        game = _priority([], [card("w1", WURM, ME), card("o1", OX, ME)], [], []).game.raw
        game["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
        game["combat"] = {"blockers": [{"attackerId": instance, "blockerId": "b2"}]}
        engine = Decision("d", ME, {"id": "d", "kind": "priority", "options": [], "playerId": ME}, Game(game, ME))
        node, _ = agent._follow(search, line, engine, root.marking)
        assert node is after[blocked]

# -- mana payments ----------------------------------------------------------------------------------

ISLAND = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
COAST = {"name": "Coast", "typeLine": "Land — Island", "manaCost": "", "rules": []}
BIG_BOLT = {**BOLT, "name": "Big Bolt", "manaCost": "{1}{R}"}


def _lands() -> tuple[Any, dict[str, float], Transition]:
    """Big Bolt ({1}{R}) in hand; an Island, a Coast (another land making {U}) and two Mountains."""
    net = build_petri_net([BIG_BOLT, ISLAND, COAST, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Island": 1, "bf:me:Coast": 1, "bf:me:Mountain": 2, "lands:me": 4,
                    "hand:me:Big Bolt": 1, "hand:me": 1})
    bolt = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Big Bolt")
    return net, marking, bolt


def test_two_lands_making_one_colour_are_one_class_and_payments_differ_by_colour() -> None:
    net, marking, bolt = _lands()
    mover = AndOrSearch(net, "me").my_moves
    assert mover.mana_group["mana:me:Island:type:U"] == mover.mana_group["mana:me:Coast:type:U"]
    assert mover.mana_group["mana:me:Mountain:type:R"] != mover.mana_group["mana:me:Island:type:U"]
    payments = mover.payments(marking, bolt)
    assert payments[0] == mover.with_mana(marking, bolt)  # the greedy payment first
    paid = sorted(tuple(sorted(s.transition.split(":")[2] for s in p)) for p in payments)
    # the generic mana from a blue land (Island or Coast: one payment) or from the second Mountain
    assert len(payments) == 2 and paid[1] == ("Mountain", "Mountain")
    moves = [steps for steps, _ in mover.moves(marking, choices=[bolt], forced=False)]
    assert len(moves) == 2
    mover.all_payments = False  # the greedy payment only
    assert len(mover.moves(marking, choices=[bolt], forced=False)) == 1


def test_interchangeable_taps_before_a_cast_are_one_move_not_one_per_order() -> None:
    """Five lands making {R} under four names, a {3}{R} spell: one payment (four taps of one class),
    so one move, not one per order or per choice of the four lands."""
    peak, crag, cliff = ({"name": n, "typeLine": "Land — Mountain", "manaCost": "", "rules": []}
                         for n in ("Peak", "Crag", "Cliff"))
    fireball = {**BOLT, "name": "Fireball", "manaCost": "{3}{R}"}
    net = build_petri_net([fireball, MOUNTAIN, peak, crag, cliff], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Mountain": 2, "bf:me:Peak": 1, "bf:me:Crag": 1, "bf:me:Cliff": 1, "lands:me": 5,
                    "hand:me:Fireball": 1, "hand:me": 1})
    cast = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Fireball")
    mover = AndOrSearch(net, "me").my_moves
    assert len({mover.mana_group[f"mana:me:{n}:type:R"] for n in ("Mountain", "Peak", "Crag", "Cliff")}) == 1
    assert len(mover.payments(marking, cast)) == 1
    moves = [steps for steps, _ in mover.moves(marking, choices=[cast], forced=False)]
    assert len(moves) == 1 and len(moves[0]) == 5  # four taps, then the cast


def test_a_land_with_another_use_is_its_own_class() -> None:
    net, _, _ = _lands()
    net.transitions["act:me:Coast:0"] = Transition("act:me:Coast:0", "activate", "me", "Coast",
                                                   inputs=[("bf:me:Coast", const(1))],
                                                   outputs=[("tapped:me:Coast", const(1)), ("drawReq:me", const(1))])
    group = AndOrSearch(net, "me").my_moves.mana_group
    assert group["mana:me:Island:type:U"] != group["mana:me:Coast:type:U"]


def test_an_untap_effect_makes_a_land_its_own_class() -> None:
    net, _, _ = _lands()
    net.transitions["untap:me:Coast"] = Transition("untap:me:Coast", "trigger", "me", "Coast",
                                                   inputs=[("tapped:me:Coast", const(1))],
                                                   outputs=[("bf:me:Coast", const(1))])
    group = AndOrSearch(net, "me").my_moves.mana_group
    assert group["mana:me:Island:type:U"] != group["mana:me:Coast:type:U"]


def test_a_planned_payment_taps_its_sources_then_casts() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _, bolt = _lands()
    lands = [("i1", ISLAND, "U"), ("m1", MOUNTAIN, "R"), ("m2", MOUNTAIN, "R")]
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "b1", "definition": BIG_BOLT}],
                        "battlefield": [{"instanceId": i, "controller": ME, "owner": ME, "definition": d}
                                        for i, d, _ in lands],
                        "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    options = [{"id": f"mana-{i}", "kind": "activateAbility", "cardInstanceId": i, "label": f"Tap {d['name']}",
                "decisions": {"manaAbility": True, "manaProduced": [c]}} for i, d, c in lands]
    options += [{"id": "cast-b1", "kind": "castSpell", "cardInstanceId": "b1", "label": "Cast Big Bolt",
                 "decisions": {}}]
    decision_ = Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("mana:me:Mountain:type:R"), Step("mana:me:Mountain:type:R"), Step(bolt.id)]
    agent._pay(decision_, net, plan)
    # both Mountains, not the Island the Engine's own payment might take: one tap per decision
    assert agent._first_action(net, plan) == plan[0]
    assert {a.id for a in agent._matching(decision_, net, plan[0])} == {"mana-m1", "mana-m2"}
    _, result = agent._search(decision_)
    assert result.plan == plan[1:] and agent._first_action(net, result.plan) == plan[1]
    _, result = agent._search(decision_)
    assert result.plan == plan[2:] and agent._first_action(net, result.plan) == plan[2]
    assert agent._paying is None and agent.counters["pay.step"] == 2


# -- partial-order reduction --------------------------------------------------------------------------


def _independent_moves() -> tuple[Any, AndOrSearch, dict[str, float]]:
    """Three free abilities of mine: A and B touch their own places; C reads what A makes."""
    net, marking = position(["Wurm"])
    for name, taken, made, read in (("A", "tokA", "madeA", None), ("B", "tokB", "madeB", None),
                                    ("C", "tokC", "madeC", "madeA")):
        for place in (taken, made):
            net.place(place, "test", "me")
        net.add(Transition(f"act:me:{name}", "activate", "me", name, inputs=[(taken, const(1))],
                           outputs=[(made, const(1))], reads=[(read, const(0))] if read else []))
    search = AndOrSearch(net, "me")
    marking = net.settle({**marking, "tokA": 1.0, "tokB": 1.0, "tokC": 1.0})
    return net, search, marking


def _move(net: Any, marking: dict[str, float], name: str) -> tuple[tuple[Any, ...], Node]:
    from deepdeck_examples.effect_graph.search import Step

    return (Step(f"act:me:{name}"),), Node(net.fire(marking, net.transitions[f"act:me:{name}"]), mine=False)


def test_a_later_move_sleeps_on_the_earlier_independent_ones() -> None:
    net, search, marking = _independent_moves()
    node = Node(marking, mine=True)
    kept = search._asleep(node, [_move(net, marking, x) for x in "ABC"])
    sleep = {steps[0].transition: child.sleep for steps, child in kept}
    assert sleep["act:me:A"] == frozenset()
    assert sleep["act:me:B"] == {"act:me:A"}  # B then A reaches what A then B reached
    assert sleep["act:me:C"] == {"act:me:B"}  # C reads what A makes: A after C is another line


def test_a_sleeping_move_is_not_searched_and_an_answer_wakes_everything() -> None:
    net, search, marking = _independent_moves()
    node = Node(marking, mine=True, sleep=frozenset({"act:me:A"}))
    kept = search._asleep(node, [_move(net, marking, x) for x in "ABC"])
    assert [steps[0].transition for steps, _ in kept] == ["act:me:B", "act:me:C"]
    assert search.slept == 1
    # the opponent's node passes the sleep set to its pass only
    answer = Node(marking, mine=False, sleep=frozenset({"act:me:A"}))
    search._table = {}
    search._root = None
    search._expand(answer, frozenset(), True)
    passed = [child for steps, child in answer.children or [] if not steps]
    assert passed and passed[0].sleep == {"act:me:A"}
    assert all(not child.sleep for steps, child in answer.children or [] if steps)


def test_moves_paying_mana_are_not_independent() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, search, _ = _independent_moves()
    paid = (Step("mana:me:Mountain:type:R"), Step("act:me:A"))
    other = (Step("mana:me:Mountain:type:R"), Step("act:me:B"))
    assert search._independent((Step("act:me:A"),), (Step("act:me:B"),))
    assert not search._independent(paid, other)


def test_a_move_that_changes_what_an_unless_weight_reads_is_not_independent_of_it() -> None:
    from deepdeck_examples.effect_graph.petri import Guard, Unless
    from deepdeck_examples.effect_graph.search import Step

    net, search, marking = _independent_moves()
    # D needs a token on tokD, unless flag holds one; A also raises flag
    net.place("flag", "test", "me")
    net.transitions["act:me:A"].outputs.append(("flag", const(1)))
    for place in ("tokD", "madeD"):
        net.place(place, "test", "me")
    net.add(Transition("act:me:D", "activate", "me", "D", outputs=[("madeD", const(1))],
                       guards=[Guard("tokD", ">=", Unless("flag", const(1)))]))
    search = AndOrSearch(net, "me")
    marking = net.settle({**marking, "tokD": 1.0})
    assert not search._independent((Step("act:me:A"),), (Step("act:me:D"),))
    # both orders reach one position here, but D after A does not need tokD: they stay two lines
    kept = search._asleep(Node(marking, mine=True), [_move(net, marking, x) for x in "AD"])
    assert {steps[0].transition: child.sleep for steps, child in kept}["act:me:D"] == frozenset()


def test_the_reduced_search_still_proves_and_reports_no_disproof() -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    search.reduce = True
    assert search.prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    net, marking = position(["Bear"], their_life=20)
    search = AndOrSearch(net, "me")
    search.reduce = True
    assert search.prove(marking, max_nodes=2000, max_seconds=10).status == "budget"


# -- following a line: the Engine's options the plan's move is -----------------------------------------


def test_a_divergence_the_proof_survives_is_proven_again_not_distrusted() -> None:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=10000, pns_ms=10000, expectimax_ms=2000)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    passing = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    first = asyncio.run(agent.make_decision(decision("priority", "precombatMain", passing, mine)))
    assert first.action_id == "pass" and agent.counters["pns.proven"] == 1
    # I lost life the proof did not foresee: the line diverges, the win does not
    later = decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)
    later.game.raw["players"][0]["life"] = 17
    second = asyncio.run(agent.make_decision(Decision("d", ME, later.raw, Game(later.game.raw, ME))))
    assert agent.counters["line.mismatch"] == 1 and agent.counters["line.reproved"] == 1
    assert agent._distrust is None and second.action_id in {"attack:w1", "attack:o1"}


def _with(net: Any, transition: Transition) -> Any:
    for place, _ in [*transition.inputs, *transition.outputs]:
        net.place(place, "test", "me")
    net.add(transition)
    return net


def _priority(hand: list[dict[str, Any]], battlefield: list[dict[str, Any]], graveyard: list[dict[str, Any]],
              options: list[dict[str, Any]], stats: dict[str, Any] | None = None) -> Decision:
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "calculatedStats": stats or {},
           "players": [{"id": ME, "life": 20, "library": [], "hand": hand, "battlefield": battlefield,
                        "graveyard": graveyard, "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))


def test_a_regeneration_shield_goes_on_the_creature_and_side_the_plan_shields() -> None:
    from deepdeck_examples.effect_graph.petri import register_kind
    from deepdeck_examples.effect_graph.search import Step

    dab = {**creature("Dab", 0, 0), "typeLine": "Instant"}
    net, _ = position(["Wurm"])
    register_kind(net, "opponent", "Wurm", power=6, toughness=6, card="Wurm")
    for side in ("me", "opponent"):
        _with(net, Transition(f"cast:me:Dab#shield:{side}:Wurm", "cast", "me", "Dab", f"Dab: shield {side} Wurm",
                              inputs=[("hand:me:Dab", const(1))], reads=[(f"bf:{side}:Wurm", const(1))],
                              outputs=[(f"shield:{side}:Wurm", const(1))], provenance={"card": "Dab", "shield": "Wurm"}))
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "d1", "label": "Cast Dab",
                "decisions": {"castSourceZone": "hand", "targetPermanent": [{"instanceId": i}]}}
               for i in ("w9", "o1", "w1")]  # their Wurm first, as the Engine may list it
    decision_ = _priority([{"instanceId": "d1", "definition": dab}], [card("w1", WURM, ME), card("o1", OX, ME)], [],
                          options)
    decision_.game.raw["players"][1]["battlefield"] = [card("w9", WURM, THEM)]
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Dab#shield:me:Wurm"))] == ["cast-w1"]
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Dab#shield:opponent:Wurm"))] == ["cast-w9"]


def test_a_card_that_enters_as_a_copy_copies_the_permanent_the_plan_names() -> None:
    from deepdeck_examples.effect_graph.search import Step

    mimic = creature("Mimic", 0, 0)
    net, _ = position(["Wurm", "Ox"])
    _with(net, Transition("cast:me:Mimic~copy:Ox", "cast", "me", "Mimic", "Mimic, as a copy of Ox",
                          inputs=[("hand:me:Mimic", const(1))], outputs=[("new:me:Ox", const(1))],
                          provenance={"card": "Mimic", "copies": "Ox"}))
    cast = [{"id": "cast", "kind": "castSpell", "cardInstanceId": "m1", "label": "Cast Mimic",
             "decisions": {"castSourceZone": "hand"}}]
    board = [card("w1", WURM, ME), card("o1", OX, ME)]
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_priority([{"instanceId": "m1", "definition": mimic}], board, [], cast),
                                          net, Step("cast:me:Mimic~copy:Ox"))] == ["cast"]
    raw = _priority([], board, [], []).game.raw
    labels = {"": "Do not copy a permanent", "w1": "Copy Wurm", "o1": "Copy Ox"}
    ask = {"id": "r", "kind": "replacementChoice", "playerId": ME,
           "sourceCard": {"instanceId": "m1", "definition": {k: mimic[k] for k in ("name", "typeLine", "rules")}},
           "options": [{"id": f"choose:entryCopy:{k}", "kind": "chooseResolution", "cardInstanceId": "m1",
                        "label": labels[i], "decisions": {"entryCopy": [i] if i else []}}
                       for k, i in enumerate(("", "w1", "o1"))]}
    response = asyncio.run(agent.make_decision(Decision("r", ME, ask, Game(raw, ME))))
    assert response.action_id == "choose:entryCopy:2" and agent.counters["planned.copy"] == 1


def test_a_mana_trigger_adds_the_colour_the_plan_chose() -> None:
    from deepdeck_examples.effect_graph.search import Step

    cobra = creature("Cobra", 2, 1)
    net, _ = position(["Cobra"], deck=(WURM, OX, cobra))
    _with(net, Transition("play:me:Vale", "land", "me", "Vale", "play Vale", outputs=[("landfall:me", const(1))]))
    for colour in "WB":
        _with(net, Transition(f"trigger:me:Cobra:0:{colour}", "trigger", "me", "Cobra", "Cobra adds mana",
                              inputs=[("landfall:me", const(1))],
                              outputs=[(f"mana:me:{colour}", const(1)), ("mana:me", const(1))],
                              provenance={"card": "Cobra", "ability": 0}))
    plan = [Step("play:me:Vale"), Step("trigger:me:Cobra:0:B"), Step("pass:me:main1")]
    agent = AdversarialPlannerAgent(Stub())
    assert agent._first_action(net, plan) is plan[0] and agent._colours == [("cobra", "B")]
    raw = _priority([], [card("c1", cobra, ME)], [], []).game.raw
    ask = {"id": "r", "kind": "resolutionChoice", "playerId": ME,
           "sourceCard": {"instanceId": "c1", "definition": {k: cobra[k] for k in ("name", "typeLine", "rules")}},
           "options": [{"id": f"add-{c}", "kind": "chooseResolution", "cardInstanceId": "c1", "label": f"Add {{{c}}}"}
                       for c in "WUBRG"]}
    response = asyncio.run(agent.make_decision(Decision("r", ME, ask, Game(raw, ME))))
    assert response.action_id == "add-B" and agent.counters["planned.colour"] == 1 and not agent._colours


def test_the_engine_option_takes_the_card_the_plan_picks() -> None:
    from deepdeck_examples.effect_graph.search import Step

    raise_ = {**creature("Raise", 0, 0), "typeLine": "Sorcery"}
    net, _ = position([])
    _with(net, Transition("cast:me:Raise:Ox", "cast", "me", "Raise", "Raise: Ox", inputs=[("hand:me:Raise", const(1))],
                          outputs=[("bf:me:Ox", const(1))], provenance={"card": "Raise", "picks": "Ox"}))
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "r1", "label": "Cast Raise from hand",
                "decisions": {"castSourceZone": "hand", "targetCard": [{"card": {"instanceId": i}}]}}
               for i in ("w1", "o1")]
    decision_ = _priority([{"instanceId": "r1", "definition": raise_}], [],
                          [{"instanceId": "w1", "definition": WURM}, {"instanceId": "o1", "definition": OX}], options)
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Raise:Ox"))] == ["cast-o1"]


def test_an_ability_on_its_own_source_is_activated_from_the_copy_of_the_moves_kind() -> None:
    from deepdeck_examples.effect_graph.petri import register_kind
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm"])
    register_kind(net, "me", "Wurm+menace", power=5, toughness=5, keywords={"menace"}, card="Wurm")
    for kind in ("Wurm", "Wurm+menace"):
        _with(net, Transition(f"act:me:Wurm:0+menace@{kind}", "activate", "me", "Wurm", f"Wurm: {kind} gets menace",
                              inputs=[(f"bf:me:{kind}", const(1))], outputs=[("bf:me:Wurm+menace", const(1))],
                              provenance={"card": "Wurm", "ability": 0, "grant": "menace", "kind": kind}))
    options = [{"id": f"act-{i}", "kind": "activateAbility", "cardInstanceId": i, "label": "Activate Wurm",
                "decisions": {"abilityRuleIndex": 0}} for i in ("w1", "w2")]
    stats = {"w1": {"keywords": ["menace"]}, "w2": {}}
    decision_ = _priority([], [card("w1", WURM, ME), card("w2", WURM, ME)], [], options, stats)
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("act:me:Wurm:0+menace@Wurm"))] == ["act-w2"]
    assert [a.id for a in agent._matching(decision_, net, Step("act:me:Wurm:0+menace@Wurm+menace"))] == ["act-w1"]


def test_a_spell_aimed_at_the_bare_copy_does_not_target_the_one_wearing_an_aura() -> None:
    from deepdeck_examples.effect_graph.petri import register_kind
    from deepdeck_examples.effect_graph.search import Step

    pump = {**creature("Pump", 0, 0), "typeLine": "Instant"}
    net, _ = position(["Wurm"])
    register_kind(net, "me", "Wurm+reach", power=7, toughness=7, keywords={"reach"}, card="Wurm")
    for kind in ("Wurm", "Wurm+reach"):
        _with(net, Transition(f"cast:me:Pump@{kind}:mine", "cast", "me", "Pump", f"Pump: {kind}",
                              inputs=[("hand:me:Pump", const(1))], reads=[(f"bf:me:{kind}", const(1))],
                              outputs=[("pumped", const(1))], provenance={"card": "Pump", "target": kind}))
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "p1", "label": "Cast Pump",
                "decisions": {"targetPermanent": {"instanceId": i}}} for i in ("w1", "w2")]
    aura = {"instanceId": "a1", "controller": ME, "owner": ME, "attachedTo": "w1",
            "definition": {**creature("Web", 0, 0), "typeLine": "Enchantment - Aura"}}
    decision_ = _priority([{"instanceId": "p1", "definition": pump}],
                          [card("w1", WURM, ME), card("w2", WURM, ME), aura], [], options)
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Pump@Wurm:mine"))] == ["cast-w2"]
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Pump@Wurm+reach:mine"))] == ["cast-w1"]



def test_an_aura_whose_enter_trigger_aims_at_their_creature_enchants_mine() -> None:
    """"Enchant creature; when it enters, tap target creature an opponent controls": the cast
    goes on my creature the plan enchants, the trigger's target on theirs."""
    from deepdeck_examples.effect_graph.search import Step

    snare = {**creature("Snare", 0, 0), "typeLine": "Enchantment - Aura"}
    net, _ = position(["Wurm"])
    _with(net, Transition("cast:me:Snare@Bear@Wurm", "cast", "me", "Snare", "Snare on Wurm, tap Bear",
                          inputs=[("hand:me:Snare", const(1))],
                          reads=[("bf:me:Wurm", const(1)), ("bf:opponent:Bear", const(1))],
                          outputs=[("enchants:me:Snare:me:Wurm", const(1)), ("tapped:opponent:Bear", const(1))],
                          provenance={"card": "Snare", "target": "Bear", "effect": "tapPermanent",
                                      "enchants": "Wurm"}))
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast Snare",
                "decisions": {"castSourceZone": "hand", "enchantTarget": {"instanceId": i}}}
               for i in ("b2", "w1")]  # their Bear first, as the Engine may list it
    snare_in_hand = {"instanceId": "s1", "controller": ME, "owner": ME, "definition": snare}
    decision_ = _priority([snare_in_hand], [card("w1", WURM, ME)], [], options)
    decision_.game.raw["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Snare@Bear@Wurm"))] == ["cast-w1"]
    assert agent.counters["follower.enchantMismatch"] == 0
    # the enter trigger's target, as it resolves: their Bear, not my Wurm
    targets = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "s1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("w1", "b2")]
    game = _priority([], [card("w1", WURM, ME), {**snare_in_hand, "attachedTo": "w1"}], [], []).game.raw
    game["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
    raw = {"id": "r", "kind": "resolutionChoice", "options": targets, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("r", ME, raw, Game(game, ME))))
    assert response.action_id == "target-b2" and agent.counters["planned.target"] == 1
    # no option enchants my Wurm: the follower's miss is told apart from a gap of the net
    only_theirs = _priority([snare_in_hand], [card("w1", WURM, ME)], [], options[:1])
    only_theirs.game.raw["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
    agent._matching(only_theirs, net, Step("cast:me:Snare@Bear@Wurm"))
    assert agent.counters["follower.enchantMismatch"] == 1 and agent._misplay

def test_a_modal_spell_is_cast_with_one_mode_at_its_base_cost() -> None:
    from deepdeck_examples.effect_graph.search import Step

    charm = {**creature("Charm", 0, 0), "typeLine": "Instant"}
    net, _ = position([])
    _with(net, Transition("cast:me:Charm", "cast", "me", "Charm", "Charm", inputs=[("hand:me:Charm", const(1))],
                          outputs=[("charmed", const(1))], provenance={"card": "Charm"}))
    options = [{"id": f"cast-{'-'.join(modes)}", "kind": "castSpell", "cardInstanceId": "c1", "label": "Cast Charm",
                "decisions": {"castSourceZone": "hand", "chosenModes": modes}}
               for modes in (["mode1", "mode2"], ["mode2"], ["mode1", "mode2", "mode3"])]
    decision_ = _priority([{"instanceId": "c1", "definition": charm}], [], [], options)
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Charm"))] == ["cast-mode2"]


# -- the opponent's activated abilities in my turn ------------------------------------------------------


def _with_their_ability(outputs: list[tuple[str, Any]]) -> tuple[Any, dict[str, float]]:
    """Wurm and Ox against a Bear at 5 life, and an ability of the opponent's they may activate
    whenever they have priority, once (a charge it uses up)."""
    from deepdeck_examples.effect_graph.petri import instant_window

    net, marking = position(["Wurm", "Ox"])
    net.place("charge:opponent", "test", "opponent")
    net.add(Transition("act:opponent:Bear:0", "activate", "opponent", "Bear", "Bear's ability",
                       inputs=[("charge:opponent", const(1))], outputs=outputs,
                       reads=[(instant_window("opponent"), const(1))], provenance={"card": "Bear", "ability": 0}))
    return net, {**marking, "charge:opponent": 1.0}


def test_an_ability_the_opponent_activates_in_my_turn_is_an_answer() -> None:
    # a second blocker made at instant speed: both attackers blocked, no win this turn
    net, marking = _with_their_ability([("bf:opponent:Bear", const(1)), ("creatures:opponent", const(1)),
                                        ("perms:opponent", const(1))])
    search = AndOrSearch(net, "me")
    assert search.prove(marking, max_nodes=5000, max_seconds=20).status == "unproven"  # (no win this turn)
    answered = [steps for node in search._table.values() if not node.mine and node.children
                for steps, _ in node.children if steps]
    assert any(s.transition == "act:opponent:Bear:0" for steps in answered for s in steps)


def test_an_ability_off_every_landmark_is_still_an_answer_and_the_proof_holds() -> None:
    # it moves a counter no plan reads: searched all the same (only the search shows it changes nothing)
    net, marking = _with_their_ability([("counter:opponent", const(1))])
    net.place("counter:opponent", "test", "opponent")
    search = AndOrSearch(net, "me")
    assert search.prove(marking, max_nodes=5000, max_seconds=20).status == "proven"
    answered = [steps for node in search._table.values() if not node.mine and node.children
                for steps, _ in node.children if steps]
    assert any(s.transition == "act:opponent:Bear:0" for steps in answered for s in steps)


def test_payments_other_than_the_greedy_one_are_searched_once_it_loses() -> None:
    # Big Bolt ({1}{R}) and a blue Bolt ({U}) at their 6 life with an Island and two Mountains:
    # Big Bolt's generic mana must come from a Mountain, or the blue Bolt has no blue left
    blue = {**BOLT, "name": "Blue Bolt", "manaCost": "{U}"}
    net = build_petri_net([BIG_BOLT, blue, ISLAND, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Island": 1, "bf:me:Mountain": 2, "lands:me": 3, "hand:me:Big Bolt": 1,
                    "hand:me:Blue Bolt": 1, "hand:me": 2, "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": 6})
    search = AndOrSearch(net, "me")
    big = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Big Bolt" and "@" not in t.id)
    settled = search.my_moves.settle(marking)
    greedy = search.my_moves.with_mana(settled, big)
    assert greedy is not None and any("Island" in s.transition for s in greedy)  # the greedy payment loses
    moves = search.my_moves.moves(settled, choices=[big], forced=False, greedy_only=True)
    assert len(moves) == 1 and search.my_moves.held_back
    # the payment searched first keeps the Island: the blue Bolt in hand still needs blue
    assert [s.transition for s in moves[0][0]].count("mana:me:Mountain:type:R") == 2
    result = search.prove(marking, max_nodes=5000, max_seconds=20)
    assert result.status == "proven"
    paid = [s.transition for steps, side in result.line if side == "me" and any(x.transition == big.id for x in steps)
            for s in steps]
    assert paid.count("mana:me:Mountain:type:R") == 2
    # the root first holds each move's greedy payment; once they all lose, every payment
    search._table = {}
    search._root = None
    root = Node(settled, mine=True, evaluated=True, h_me=2.0)
    search._expand(root, frozenset(), True)
    first = len(root.children or [])
    assert root.held
    for _, child in root.children or []:
        child.pn, child.dn = INF, 0.0
    search._update(root)
    assert root.children is None and root.pn < INF
    search._expand(root, frozenset(), True)
    assert not root.held and len(root.children or []) > first


def test_counters_go_on_the_creature_of_the_side_the_variant_names() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm"])
    _with(net, Transition("act:me:Wurm:1#me:Ox", "activate", "me", "Wurm", "Wurm: a counter on Ox",
                          inputs=[("bf:me:Wurm", const(1))], outputs=[("bf:me:Wurm", const(1))],
                          provenance={"card": "Wurm", "ability": 1, "counters": "Ox"}))
    options = [{"id": f"act-{i}", "kind": "activateAbility", "cardInstanceId": "w1", "label": "Activate Wurm",
                "decisions": {"abilityRuleIndex": 1, "targetPermanent": [{"permanent": {"instanceId": i}}]}}
               for i in ("o2", "o1")]
    decision_ = _priority([], [card("w1", WURM, ME), card("o1", OX, ME)], [], options)
    decision_.game.raw["players"][1]["battlefield"].append(card("o2", OX, THEM))
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("act:me:Wurm:1#me:Ox"))] == ["act-o1"]


def test_a_target_chosen_as_the_trigger_resolves_is_the_one_the_plan_aimed_at() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",), lands=1, deck=(WURM, ZAP))
    zap = {"instanceId": "z1", "controller": ME, "owner": ME, "definition": ZAP}
    cast = [{"id": "cast-zap", "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zap",
             "decisions": {"castSourceZone": "hand"}}]  # the target is chosen later
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_priority([zap], [], [], cast), net, Step("cast:me:Zap@Bear"))] == ["cast-zap"]
    # the trigger's target, as it resolves: my own Wurm first, their Bear second
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "z1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("w1", "b2")]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME}
    game = _priority([], [card("w1", WURM, ME)], [], []).game.raw
    game["players"][0]["hand"] = [zap]
    game["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "target-b2" and agent.counters["planned.target"] == 1
    # the planned Bear left in response: another of their permanents, never my own Wurm
    assert [a.id for a in agent._matching(_priority([zap], [], [], cast), net, Step("cast:me:Zap@Bear"))] == ["cast-zap"]
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "z1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("w1", "o2")]
    game["players"][1]["battlefield"] = [card("o2", OX, THEM)]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "target-o2" and agent.counters["planned.targetGone"] == 1


def test_a_card_selection_as_the_trigger_resolves_takes_the_card_the_plan_aimed_at() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",), lands=1, deck=(WURM, ZAP))
    zap = {"instanceId": "z1", "controller": ME, "owner": ME, "definition": ZAP}
    cast = [{"id": "cast-zap", "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zap",
             "decisions": {"castSourceZone": "hand"}}]
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_priority([zap], [], [], cast), net, Step("cast:me:Zap@Bear"))] == ["cast-zap"]
    # "choose a permanent": a card selection whose options name the cards as bare ids
    options = [{"id": f"select-{i}", "kind": "chooseResolution", "cardInstanceId": "z1", "label": "Choose",
                "decisions": {"effect0:selectedPermanents": [i]}} for i in ("w1", "b2")]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME,
           "choice": {"kind": "cardSelection", "decisionId": "effect0:selectedPermanents",
                      "candidateCardInstanceIds": ["w1", "b2"], "minimum": 1, "maximum": 1}}
    game = _priority([], [card("w1", WURM, ME)], [], []).game.raw
    game["players"][0]["hand"] = [zap]
    game["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.card_instance_ids == ["b2"] and agent.counters["planned.target"] == 1


def _zap_cast(*targets: tuple[str, ...], x: int | None = None) -> list[dict[str, Any]]:
    out = []
    for ids in targets:
        decisions: dict[str, Any] = {"castSourceZone": "hand", **({"xValue": x} if x is not None else {})}
        for n, i in enumerate(ids, 1):
            decisions[f"targetPermanent{n}"] = [{"permanent": {"instanceId": i}}]
        out.append({"id": "cast-" + "-".join(ids), "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zap",
                    "decisions": decisions})
    return out


ZAP_IN_HAND = {"instanceId": "z1", "controller": ME, "owner": ME, "definition": ZAP}


def _zap_decision(options: list[dict[str, Any]], mine: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> Decision:
    decision_ = _priority([ZAP_IN_HAND], mine, [], options)
    decision_.game.raw["players"][1]["battlefield"] = theirs
    return decision_


def test_a_fight_takes_my_creature_and_the_opponents_creature_the_plan_names() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm"], hand=("Zap",))
    _with(net, Transition("cast:me:Zap@fight:Wurm:Bear", "cast", "me", "Zap", "Zap: Wurm fights Bear",
                          provenance={"card": "Zap", "fight": ["Wurm", "Bear"]}))
    decision_ = _zap_decision(_zap_cast(("w1", "o1"), ("w1", "b2")), [card("w1", WURM, ME), card("o1", OX, ME)],
                              [card("b2", BEAR, THEM)])
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Zap@fight:Wurm:Bear"))] == ["cast-w1-b2"]


def test_a_target_is_on_the_side_whose_permanent_the_move_takes() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",), deck=(WURM, BEAR))
    for t_id, side in (("cast:me:Zap@Bear:mine", "me"), ("cast:me:Zap@Bear", "opponent")):
        _with(net, Transition(t_id, "cast", "me", "Zap", "Zap", inputs=[(f"bf:{side}:Bear", const(1))],
                              provenance={"card": "Zap", "target": "Bear"}))
    decision_ = _zap_decision(_zap_cast(("b1",), ("b2",)), [card("b1", BEAR, ME)], [card("b2", BEAR, THEM)])
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Zap@Bear:mine"))] == ["cast-b1"]
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Zap@Bear"))] == ["cast-b2"]


def test_the_x_the_plan_pays() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",))
    _with(net, Transition("cast:me:Zap:x2", "cast", "me", "Zap", "Zap (X=2)", provenance={"card": "Zap", "x": 2}))
    options = [*_zap_cast(("b2",), x=1), *_zap_cast(("b2",), x=2)]
    options[1]["id"] = "cast-x2"
    agent = AdversarialPlannerAgent(Stub())
    found = agent._matching(_zap_decision(options, [], [card("b2", BEAR, THEM)]), net, Step("cast:me:Zap:x2"))
    assert [a.id for a in found] == ["cast-x2"]


def test_a_move_the_view_cannot_see_is_blind() -> None:
    from types import SimpleNamespace

    from deepdeck_examples.net_adversary import _blind

    net, _ = position(["Wurm"])
    node = SimpleNamespace
    # attacking before and after first-strike damage: the same view, another place
    assert _blind(net, [node(marking={"atk:me:Wurm": 1.0}), node(marking={"struck:me:Wurm": 1.0})])
    assert not _blind(net, [node(marking={"bf:me:Wurm": 1.0}), node(marking={"atk:me:Wurm": 1.0})])


def test_a_change_the_view_cannot_see_is_explained_by_a_move_the_follower_played() -> None:
    from deepdeck_examples.net_adversary import _unexplained

    net, _ = position(["Wurm"])
    _with(net, Transition("act:me:Key:0+unblockable@Wurm", "activate", "me", "Key", "Key: Wurm unblockable",
                          inputs=[("bf:me:Wurm", const(1))], outputs=[("bf:me:Wurm+unblockable", const(1))]))
    unseen = ["bf:me:Wurm+unblockable"]
    assert _unexplained(net, unseen, ()) == unseen  # not played: the node may assume it
    assert _unexplained(net, unseen, {"act:me:Key:0+unblockable@Wurm"}) == []


def test_the_target_of_the_trigger_of_the_card_a_move_puts_onto_the_battlefield() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm"])
    t_id = "act:me:Wurm:0:Ox@Bear"  # the Wurm returns an Ox; the Ox's enter trigger targets their Bear
    _with(net, Transition(t_id, "activate", "me", "Wurm", "Wurm: Ox -> Bear", inputs=[("bf:opponent:Bear", const(1))],
                          provenance={"card": "Wurm", "ability": 0, "picks": "Ox", "entered": "Ox", "target": "Bear"}))
    activate = [{"id": "act-w", "kind": "activateAbility", "cardInstanceId": "w1", "label": "Activate Wurm",
                 "decisions": {"abilityRuleIndex": 0}}]
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_priority([], [card("w1", WURM, ME)], [], activate), net, Step(t_id))] == ["act-w"]
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "o1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("x3", "b2")]
    game = _priority([], [card("w1", WURM, ME), card("o1", OX, ME)], [], []).game.raw
    game["players"][1]["battlefield"] = [card("x3", OX, THEM), card("b2", BEAR, THEM)]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "target-b2" and agent.counters["planned.target"] == 1
def test_the_search_stops_before_the_engines_deadline() -> None:
    import time as clock

    agent = AdversarialPlannerAgent(Stub(), pns_nodes=10**9, first_pns_ms=600_000, pns_ms=600_000, carry_tree=True,
                                   play_most_proving=True)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    asked = decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)
    asked.raw["deadlineUnixMs"] = 1000 * clock.time() + 3000  # 3 s: the search gets at most 3 - 2 - 0.3 s
    started = clock.perf_counter()
    response = asyncio.run(agent.make_decision(asked))
    assert clock.perf_counter() - started < 3.0
    assert agent.counters["pns.deadlineCapped"] == 1 and response.action_id in {"attack:w1", "attack:o1", "finish"}


# -- held activations, equip, a returned land -----------------------------------------------------


def _held_chain(net: Any, root_marking: dict[str, float], moves: list[str]) -> list[Node]:
    """A proven line from `root_marking`: my moves, each answered by the opponent's pass."""
    from deepdeck_examples.effect_graph.search import Step

    nodes = [Node(dict(root_marking), mine=True, pn=0.0, evaluated=True)]
    for move in moves:
        after = Node(dict(root_marking), mine=True, pn=0.0, evaluated=True, children=[])
        answer = Node(dict(root_marking), mine=False, pn=0.0, evaluated=True, children=[((), after)])
        nodes[-1].children = [((Step(move),), answer)]
        nodes.append(after)
    return nodes


def test_an_instant_between_two_held_activations_is_cast_above_the_first() -> None:
    salve = {**creature("Salve", 0, 0), "typeLine": "Instant"}
    net, marking = position(["Ox"], hand=("Salve",), deck=(WURM, OX, salve))
    for x in (2, 1):
        pending = f"pending:me:Ox:0:n{x}"
        _with(net, Transition(f"act:me:Ox:0:n{x}~hold", "activate", "me", "Ox", f"Ox X={x} (held)",
                              outputs=[(pending, const(1)), ("stack:me", const(1))],
                              provenance={"card": "Ox", "ability": 0, "pending": pending, "hold": True}))
        _with(net, Transition(f"act:me:Ox:0:n{x}~resolve", "resolve", "me", "Ox", f"Ox X={x} resolves",
                              inputs=[(pending, const(1)), ("stack:me", const(1))],
                              provenance={"card": "Ox", "ability": 0, "pending": pending}))
    _with(net, Transition("cast:me:Salve", "cast", "me", "Salve", "Salve: gain life",
                          inputs=[("hand:me:Salve", const(1))], provenance={"card": "Salve"}))
    held = {**net.settle(marking), "pending:me:Ox:0:n2": 1.0, "stack:me": 1.0}
    chain = _held_chain(net, held, ["cast:me:Salve", "act:me:Ox:0:n1~hold", "act:me:Ox:0:n1~resolve",
                                    "act:me:Ox:0:n2~resolve"])
    andor = AndOrSearch(net, "me")
    agent = AdversarialPlannerAgent(Stub())
    agent._line = {"net": net, "andor": andor, "root": chain[0], "node": chain[0],
                   "baseline": (view(net, held), view(net, held))}
    agent._searcher = lambda decision_: (net, andor)  # type: ignore[method-assign]
    agent._marking = lambda net_, decision_: dict(held)  # type: ignore[method-assign]
    agent._prepare = lambda *args: None  # type: ignore[method-assign]
    agent._follow = lambda *args: (chain[0], [])  # type: ignore[method-assign]
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"},
               {"id": "cast-salve", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast Salve",
                "decisions": {"castSourceZone": "hand"}}]
    decision_ = _priority([{"instanceId": "s1", "controller": ME, "definition": salve}], [card("o1", OX, ME)], [],
                          options)
    decision_.game.raw["stack"] = [{"controller": ME, "abilityKind": "activatedAbility", "sourceId": "o1"}]
    response = asyncio.run(agent._priority(decision_))
    assert response.action_id == "cast-salve"  # not a pass: the held X=2 would resolve alone
    assert agent.counters["line.heldStack"] == 1 and not agent.counters["line.waitStack"]


RIG = {"name": "Rig", "typeLine": "Artifact — Equipment", "power": None, "toughness": None, "rules": []}


def _equip(net: Any) -> list[Any]:
    from deepdeck_examples.effect_graph.search import Step

    _with(net, Transition("act:me:Rig:0", "activate", "me", "Rig", "Rig: equip",
                          outputs=[("equipReq:me:Rig", const(1))], provenance={"card": "Rig", "ability": 0}))
    _with(net, Transition("attach:me:Rig:Wurm>Ox", "attach", "me", "Rig", "Rig moves to Ox",
                          inputs=[("equipReq:me:Rig", const(1))], provenance={"card": "Rig", "attach": "Ox"}))
    _with(net, Transition("pass:me:main1", "pass", "me", None, "pass"))
    return [Step("act:me:Rig:0"), Step("attach:me:Rig:Wurm>Ox"), Step("pass:me:main1")]


def test_an_equip_targets_the_creature_the_plans_attach_step_moves_it_to() -> None:
    net, _ = position(["Wurm", "Ox"])
    plan = _equip(net)
    rig = {**card("r1", RIG, ME), "attachedTo": "w1"}
    options = [{"id": f"equip-{i}", "kind": "activateAbility", "cardInstanceId": "r1", "label": "Equip",
                "decisions": {"equip": True, "abilityRuleIndex": 0},
                "targets": {"equipTarget": {"permanent": {"instanceId": i}}}} for i in ("w1", "o1")]
    decision_ = _priority([], [card("w1", WURM, ME), card("o1", OX, ME), rig], [], options)
    agent = AdversarialPlannerAgent(Stub())
    step = agent._first_action(net, plan)
    assert step is plan[0]
    assert [a.id for a in agent._matching(decision_, net, step)] == ["equip-o1"]
    # the attach is the Engine's (the equip resolving): the next move is the pass, nothing unmapped
    assert agent._first_action(net, plan[1:]) is plan[2]
    assert not agent.unmapped


def test_a_favourable_match_is_refused_when_the_node_assumes_a_move_not_sent() -> None:
    net, _ = position(["Wurm", "Ox"], lands=2)
    plan = _equip(net)
    _, marking = position(["Wurm", "Ox"], lands=2)
    root = Node(net.settle(marking), mine=True, pn=0.0, evaluated=True)
    paid = {**root.marking, "bf:me:Mountain": 0.0, "tapped:me:Mountain": 2.0, "equipReq:me:Rig": 1.0}
    later = Node(paid, mine=True, pn=0.0, evaluated=True, children=[])
    answer = Node(dict(paid), mine=False, pn=0.0, evaluated=True, children=[((), later)])
    root.children = [((plan[0],), answer)]
    observed = view(net, root.marking)
    assert observed["manaLeft:me"] > view(net, later.marking).get("manaLeft:me", 0.0)  # the Engine reads as ahead
    agent = AdversarialPlannerAgent(Stub())
    agent._observed = lambda net_, decision_, marking_: observed  # type: ignore[method-assign]
    engine = decision("priority", "precombatMain", [], [])
    line: dict[str, Any] = {"root": root, "node": root, "baseline": (observed, observed)}
    node, _ = agent._follow(AndOrSearch(net, "me"), line, engine, root.marking)
    assert node is root  # nothing was equipped: the node before the equip
    line["played"] = {"act:me:Rig:0"}
    node, _ = agent._follow(AndOrSearch(net, "me"), line, engine, root.marking)
    assert node is later  # once sent, the Engine's extra mana is only favourable


def test_a_bounce_land_returns_the_tapped_land_the_plan_names() -> None:
    from test_effect_graph_petri_bounce_land import BOUNCE
    from test_effect_graph_petri_bounce_land import ISLAND as BOUNCE_ISLAND

    from deepdeck_examples.effect_graph.search import Step

    plains = {"name": "Plains", "typeLine": "Basic Land — Plains", "manaCost": "", "rules": []}
    net = build_petri_net([BOUNCE, BOUNCE_ISLAND, plains], [BOUNCE_ISLAND])
    play = "play:me:Bounce^Island@tapped"
    assert net.transitions[play].provenance["returns"] == "Island"
    land = {**BOUNCE, "power": None, "toughness": None}
    agent = AdversarialPlannerAgent(Stub())
    options = [{"id": "play-b1", "kind": "playLand", "cardInstanceId": "b1", "label": "Play Bounce"}]
    assert [a.id for a in agent._matching(_priority([card("b1", land, ME)], [], [], options), net, Step(play))] == \
        ["play-b1"]
    island = {**BOUNCE_ISLAND, "power": None, "toughness": None}
    battlefield = [card("p1", {**plains, "power": None, "toughness": None}, ME), card("i1", island, ME),
                   card("i2", island, ME, tapped=True), card("b1", land, ME, tapped=True)]
    game = _priority([], battlefield, [], []).game.raw
    raw = {"id": "r", "kind": "resolutionChoice", "playerId": ME, "options": [],
           "sourceCard": {"instanceId": "b1", "definition": {"name": "Bounce"}},
           "choice": {"kind": "cardSelection", "decisionId": "effect0:selectedPermanents",
                      "candidateCardInstanceIds": ["p1", "i1", "i2", "b1"], "minimum": 1, "maximum": 1}}
    response = asyncio.run(agent.make_decision(Decision("r", ME, raw, Game(game, ME))))
    assert response.card_instance_ids == ["i2"] and agent.counters["planned.return"] == 1


def test_a_move_is_made_above_my_own_trigger_only_when_the_line_goes_on_with_a_move() -> None:
    salve = {**creature("Salve", 0, 0), "typeLine": "Instant"}
    net, marking = position(["Ox"], hand=("Salve",), deck=(WURM, OX, salve))
    _with(net, Transition("cast:me:Salve", "cast", "me", "Salve", "Salve: gain life",
                          inputs=[("hand:me:Salve", const(1))], provenance={"card": "Salve"}))
    _with(net, Transition("draw:me", "draw", "me", None, "draw", inputs=[("drawReq:me", const(1))]))
    settled = net.settle(marking)
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"},
               {"id": "cast-salve", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast Salve",
                "decisions": {"castSourceZone": "hand"}}]
    for moves, expected in ((["cast:me:Salve"], "cast-salve"), (["draw:me", "cast:me:Salve"], "pass")):
        chain = _held_chain(net, settled, moves)
        andor = AndOrSearch(net, "me")
        agent = AdversarialPlannerAgent(Stub())
        agent._line = {"net": net, "andor": andor, "root": chain[0], "node": chain[0],
                       "baseline": (view(net, settled), view(net, settled))}
        agent._searcher = lambda decision_, net=net, andor=andor: (net, andor)  # type: ignore[misc]
        agent._marking = lambda net_, decision_: dict(settled)  # type: ignore[method-assign]
        agent._prepare = lambda *args: None  # type: ignore[method-assign]
        agent._follow = lambda *args, node=chain[0]: (node, [])  # type: ignore[misc]
        decision_ = _priority([{"instanceId": "s1", "controller": ME, "definition": salve}], [card("o1", OX, ME)],
                              [], options)
        decision_.game.raw["stack"] = [{"controller": ME, "abilityKind": "triggeredAbility", "sourceId": "o1"}]
        assert asyncio.run(agent._priority(decision_)).action_id == expected, moves


def test_a_move_that_only_keeps_me_alive_stays_among_my_moves() -> None:
    salve = {"name": "Salve", "typeLine": "Instant", "manaCost": "{W}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 3},
                     "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    net = build_petri_net([WURM, salve, MOUNTAIN], [BEAR])
    search = AndOrSearch(net, "me")
    assert "cast:me:Salve" in {t.id for t in search.my_moves.choices}
    calm = initial_marking(net, active="me", step="main1", life=20)
    calm.update({"hand:me": 1, "hand:me:Salve": 1})
    search.prove(calm, max_nodes=50)
    assert "cast:me:Salve" in search.my_moves.held_out  # nothing threatens me: not offered
    assert not search.my_moves.held_out & set(search.me.compiled)  # a move relevant anyway stays
    near = {**calm, "lifeLost:me": 19.0, "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1}
    search.prove(near, max_nodes=50)
    assert "cast:me:Salve" not in search.my_moves.held_out  # one Bear hit from losing: offered


def test_an_adventure_cast_the_engine_offers_under_the_front_face_is_not_banned() -> None:
    from test_net_planner import SQUIRE, squire_decision

    net = build_petri_net([SQUIRE] * 20, [creature("Wurm", 5, 5)] * 20)
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 1, "hand:me:Squire // Errand": 1, "mana:me": 2, "mana:me:W": 2})
    andor = AndOrSearch(net, "me")
    agent = AdversarialPlannerAgent(Stub())
    agent._ban_refused(squire_decision(), net, andor, marking)
    assert not {"cast:me:Errand", "cast:me:Squire // Errand"} & agent._banned
    assert agent.counters["verify.refused"] == 0


BLOOM: dict[str, Any] = {"name": "Bloom", "typeLine": "Enchantment — Aura", "manaCost": "{G}", "rules": [
    {"kind": "keywordAbility", "source": {"kind": "self"},
     "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Land"}}},
    {"kind": "staticAbility", "source": {"kind": "self"},
     "activeWhile": {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}},
     "modifiers": [{"kind": "grantActivatedAbility",
                    "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}},
                    "ability": {"kind": "manaAbility", "source": {"kind": "self"},
                                "costs": [{"kind": "tap", "object": {"kind": "self"}}],
                                "effects": [{"kind": "addMana", "mana": {"kind": "chooseColor", "amount": 1},
                                             "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}}]}]}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}


def _lands_decision(tapped: dict[str, bool]) -> Decision:
    """Bloom in hand, Forests on my battlefield (some tapped): one cast option per Forest."""
    lands = [{"instanceId": i, "controller": ME, "owner": ME, "tapped": t, "definition": FOREST}
             for i, t in tapped.items()]
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "a1", "definition": BLOOM}],
                        "battlefield": lands, "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "a1", "label": "Cast Bloom from hand",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in tapped]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))


def test_an_aura_cast_on_a_land_by_name_enchants_an_untapped_copy() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net = build_petri_net([BLOOM] * 10 + [FOREST] * 10, [FOREST] * 20)
    # the plan's move: Bloom on a Forest of mine, by name (the land is no kind of the net)
    net.add(Transition("cast:me:Bloom@Forest", "cast", side="me", card="Bloom", provenance={"enchants": "Forest"}))
    agent = AdversarialPlannerAgent(Stub())
    step = Step("cast:me:Bloom@Forest")
    decision_ = _lands_decision({"f1": True, "f2": False, "f3": True})
    assert [a.id for a in agent._matching(decision_, net, step)] == ["cast-f2"]
    # every copy tapped: any of them, not a mismatch
    decision_ = _lands_decision({"f1": True, "f3": True})
    assert [a.id for a in agent._matching(decision_, net, step)] == ["cast-f1", "cast-f3"]
    # the plan's variant on a tapped Forest (the net's `enchantsTapped`): a tapped one
    net.add(Transition("cast:me:Bloom@Forest:tapped", "cast", side="me", card="Bloom",
                       provenance={"enchants": "Forest", "enchantsTapped": True}))
    decision_ = _lands_decision({"f2": False, "f3": True})
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Bloom@Forest:tapped"))] == ["cast-f3"]


def test_a_move_naming_a_permanent_to_untap_takes_a_tapped_copy() -> None:
    from deepdeck_examples.net_adversary import _in_state

    net = build_petri_net([BLOOM] * 10 + [FOREST] * 10, [FOREST] * 20)
    untap = Transition("act:me:Bloom:untap", "activate", side="me", card="Bloom", provenance={"untaps": "Forest"})
    decision_ = _lands_decision({"f1": False, "f2": True})
    assert not _in_state(decision_, net, untap, {"f1"})
    assert _in_state(decision_, net, untap, {"f2"})
    attach = Transition("act:me:Bloom:attach", "activate", side="me", card="Bloom", provenance={"attachTo": "Forest"})
    assert _in_state(decision_, net, attach, {"f1"}) and not _in_state(decision_, net, attach, {"f2"})


def test_the_target_a_trigger_of_the_plan_picks_after_its_move() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm"])
    _with(net, Transition("act:me:Wurm:0:Ox", "activate", "me", "Wurm", "Wurm: return Ox",
                          provenance={"card": "Wurm", "ability": 0, "picks": "Ox", "entered": "Ox"}))
    _with(net, Transition("trigger:me:Ox:enter0@Bear", "trigger", "me", "Ox", "Ox's trigger -> Bear",
                          reads=[("bf:opponent:Bear", const(1))], provenance={"card": "Ox", "target": "Bear"}))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("act:me:Wurm:0:Ox"), Step("trigger:me:Ox:enter0@Bear")]
    assert agent._first_action(net, plan) is plan[0]
    # the Ox's enter trigger asks its target as it goes on the stack: their Bear, not the first option
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "o1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("x3", "b2")]
    game = _priority([], [card("w1", WURM, ME), card("o1", OX, ME)], [], []).game.raw
    game["players"][1]["battlefield"] = [card("x3", OX, THEM), card("b2", BEAR, THEM)]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "target-b2" and agent.counters["planned.triggerTarget"] == 1


def test_an_aura_a_trigger_returns_enchants_the_creature_and_side_the_plan_names() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm", "Ox"])
    _with(net, Transition("act:me:Wurm:0", "activate", "me", "Wurm", "Wurm: bounce Ox",
                          provenance={"card": "Wurm", "ability": 0}))
    # the Ox's leave trigger returns the Aura it held onto the battlefield, attached to their Bear
    _with(net, Transition("trigger:me:Ox:1^Halo@Bear", "trigger", "me", "Ox", "Ox's trigger: Halo on Bear",
                          reads=[("bf:opponent:Bear", const(1))],
                          provenance={"card": "Ox", "returns": "Halo", "enchants": "Bear"}))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("act:me:Wurm:0"), Step("trigger:me:Ox:1^Halo@Bear")]
    assert agent._first_action(net, plan) is plan[0]
    # the Engine asks, as the trigger resolves, which permanent the Aura enchants: a card selection
    # among creatures of both sides, my Bear first
    candidates = ["b1", "x3", "b2"]
    options = [{"id": f"attach-{i}", "kind": "chooseResolution", "cardInstanceId": "o1", "label": "Choose",
                "decisions": {"auraEntryAttachment:s1": [i]}} for i in candidates]
    game = _priority([], [card("w1", WURM, ME), card("b1", BEAR, ME)], [card("o1", OX, ME)], []).game.raw
    game["players"][1]["battlefield"] = [card("x3", OX, THEM), card("b2", BEAR, THEM)]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME,
           "sourceCard": card("o1", OX, ME),
           "choice": {"kind": "cardSelection", "decisionId": "auraEntryAttachment:s1",
                      "candidateCardInstanceIds": candidates, "minimum": 1, "maximum": 1}}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.card_instance_ids == ["b2"] and agent.counters["planned.triggerTarget"] == 1


def test_the_card_a_move_picks_from_my_graveyard_is_its_triggers_target() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",))
    _with(net, Transition("cast:me:Zap:Wurm", "cast", "me", "Zap", "Zap: return Wurm",
                          inputs=[("hand:me:Zap", const(1)), ("gy:me:Wurm", const(1))],
                          provenance={"card": "Zap", "picks": "Wurm"}))
    cast = [{"id": "cast-zap", "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zap",
             "decisions": {"castSourceZone": "hand"}}]
    zap = {"instanceId": "z1", "controller": ME, "owner": ME, "definition": ZAP}
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_priority([zap], [], [], cast), net, Step("cast:me:Zap:Wurm"))] == ["cast-zap"]
    # the cards in my graveyard have an owner and no controller
    grave = [{"instanceId": i, "owner": ME, "definition": d} for i, d in (("o1", OX), ("w2", WURM))]
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "z1", "label": "Choose targets",
                "decisions": {"targetCard": [{"card": {"instanceId": i}}]}} for i in ("o1", "w2")]
    game = _priority([], [{**zap, "definition": ZAP}], grave, []).game.raw
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "target-w2" and agent.counters["planned.target"] == 1


def test_a_fight_takes_the_copy_with_the_counters_of_the_counted_kind() -> None:
    from deepdeck_examples.effect_graph.petri import counted_kind
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm"], hand=("Zap",))
    counted = counted_kind(net, "me", "Wurm", 3)
    _with(net, Transition(f"cast:me:Zap@fight:{counted}:Bear", "cast", "me", "Zap", "Zap: fight",
                          provenance={"card": "Zap", "fight": [counted, "Bear"]}))
    grown = {**card("w2", WURM, ME), "counters": {"+1/+1": 3}}
    decision_ = _zap_decision(_zap_cast(("w1", "b2"), ("w2", "b2")), [card("w1", WURM, ME), grown],
                              [card("b2", BEAR, THEM)])
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step(f"cast:me:Zap@fight:{counted}:Bear"))] == ["cast-w2-b2"]


def test_a_move_aimed_at_a_permanent_that_is_no_creature_aims_its_trigger() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",))
    net.place("bf:opponent:Ring", "card", "opponent")
    _with(net, Transition("cast:me:Zap@Ring", "cast", "me", "Zap", "Zap: exile Ring",
                          inputs=[("hand:me:Zap", const(1))], reads=[("bf:opponent:Ring", const(1))],
                          provenance={"card": "Zap", "target": "Ring"}))
    cast = [{"id": "cast-zap", "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zap",
             "decisions": {"castSourceZone": "hand"}}]
    zap = {"instanceId": "z1", "controller": ME, "owner": ME, "definition": ZAP}
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_priority([zap], [], [], cast), net, Step("cast:me:Zap@Ring"))] == ["cast-zap"]
    # its enter trigger asks the target as it goes on the stack: their Ring (an artifact), not my Ox
    ring = {"name": "Ring", "typeLine": "Artifact", "power": None, "toughness": None, "rules": []}
    options = [{"id": f"target-{i}", "kind": "chooseResolution", "cardInstanceId": "z1", "label": "Choose targets",
                "decisions": {"targetPermanent": [{"permanent": {"instanceId": i}}]}} for i in ("o1", "r2")]
    game = _priority([], [{**zap, "definition": ZAP}, card("o1", OX, ME)], [], []).game.raw
    game["players"][1]["battlefield"] = [card("r2", ring, THEM)]
    raw = {"id": "d", "kind": "resolutionChoice", "options": options, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "target-r2" and agent.counters["planned.target"] == 1


def test_an_aura_cast_on_a_land_enchants_the_land_the_plan_names() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",))
    for land in ("Plains", "Forest"):
        net.place(f"bf:me:{land}", "card", "me")
    _with(net, Transition("cast:me:Zap@Plains", "cast", "me", "Zap", "Zap on Plains",
                          inputs=[("hand:me:Zap", const(1))], provenance={"card": "Zap", "enchants": "Plains"}))
    lands = {name: {"name": name, "typeLine": f"Basic Land — {name}", "power": None, "toughness": None, "rules": []}
             for name in ("Plains", "Forest")}
    cast = [{"id": f"cast-zap-{i}", "kind": "castSpell", "cardInstanceId": "z1", "label": "Cast Zap",
             "decisions": {"castSourceZone": "hand", "enchantTarget": {"instanceId": i}}} for i in ("f1", "p1")]
    zap = {"instanceId": "z1", "controller": ME, "owner": ME, "definition": ZAP}
    decision_ = _priority([zap], [card("f1", lands["Forest"], ME), card("p1", lands["Plains"], ME)], [], cast)
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision_, net, Step("cast:me:Zap@Plains"))] == ["cast-zap-p1"]


def test_the_draw_a_move_makes_is_dredged_when_the_plan_dredges() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position([], hand=("Zap",))
    _with(net, Transition("cast:me:Zap", "cast", "me", "Zap", "Zap: draw", provenance={"card": "Zap"}))
    _with(net, Transition("dredge:me:Ox", "dredge", "me", "Ox", "me dredges Ox (2)", provenance={"card": "Ox"}))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("cast:me:Zap"), Step("dredge:me:Ox")]
    assert agent._first_action(net, plan) is plan[0]
    options = [{"id": "draw", "kind": "chooseResolution", "label": "Draw a card", "decisions": {"dredgeSource": None}},
               {"id": "dredge-o1", "kind": "chooseResolution", "cardInstanceId": "o1", "label": "Dredge Ox (2)",
                "decisions": {"dredgeSource": "o1"}}]
    game = _priority([], [], [{"instanceId": "o1", "owner": ME, "definition": OX}], []).game.raw
    raw = {"id": "d", "kind": "replacementChoice", "options": options, "playerId": ME}
    response = asyncio.run(agent.make_decision(Decision("d", ME, raw, Game(game, ME))))
    assert response.action_id == "dredge-o1" and agent.counters["planned.dredge"] == 1


def test_a_paid_move_still_sees_the_plans_steps_after_it() -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _, bolt = _lands()
    _with(net, Transition("dredge:me:Ox", "dredge", "me", "Ox", "me dredges Ox (2)", provenance={"card": "Ox"}))
    lands = [("m1", MOUNTAIN, "R"), ("m2", MOUNTAIN, "R")]
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [], "hand": [{"instanceId": "b1", "definition": BIG_BOLT}],
                        "battlefield": [{"instanceId": i, "controller": ME, "owner": ME, "definition": d}
                                        for i, d, _ in lands],
                        "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [],
                        "graveyard": []}]}
    options = [{"id": f"mana-{i}", "kind": "activateAbility", "cardInstanceId": i, "label": f"Tap {d['name']}",
                "decisions": {"manaAbility": True, "manaProduced": [c]}} for i, d, c in lands]
    options += [{"id": "cast-b1", "kind": "castSpell", "cardInstanceId": "b1", "label": "Cast Big Bolt",
                 "decisions": {}}]
    decision_ = Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("mana:me:Mountain:type:R"), Step("mana:me:Mountain:type:R"), Step(bolt.id), Step("dredge:me:Ox")]
    agent._pay(decision_, net, plan)
    agent._first_action(net, plan)
    _, result = agent._search(decision_)
    agent._first_action(net, result.plan)
    _, result = agent._search(decision_)
    # at the cast, the dredge the plan makes after it is known (the move's own steps alone hid it)
    assert agent._first_action(net, result.plan) == plan[2] and agent._dredge == "Ox"


def _dies_trigger(name: str, effect: str) -> dict[str, Any]:
    """A creature with "when it dies, target player <effect> 1" (a life loss, a life gain)."""
    return {**creature(name, 1, 1), "rules": [{
        "kind": "triggeredAbility", "source": {"kind": "self"},
        "event": {"kind": "permanentDied", "object": {"kind": "self"}},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "players"}}]},
        "effects": [{"kind": effect, "amount": {"kind": "integer", "value": 1},
                     "player": {"kind": "chosenTarget", "id": "targetPlayer"}}]}]}


LEECH = _dies_trigger("Leech", "loseLife")


def _player_target_choice(source: dict[str, Any]) -> Decision:
    """The Engine's target choice of the dead creature's trigger: me first, then the opponent."""
    dead = card("l1", source, ME)
    game = _priority([], [card("w1", WURM, ME)], [dead], []).game.raw
    options = [{"id": f"triggerTargets:s1:{k}", "kind": "chooseResolution", "cardInstanceId": "l1",
                "label": f"Choose targets for {source['name']}",
                "decisions": {"targetPlayer": [{"player": {"playerId": player}}]}} for k, player in enumerate((ME, THEM))]
    raw = {"id": "triggerTargets:s1", "kind": "resolutionChoice", "options": options, "playerId": ME,
           "sourceCard": dead}
    return Decision("triggerTargets:s1", ME, raw, Game(game, ME))


@pytest.mark.parametrize(("variant", "expected"), [("", "triggerTargets:s1:1"), ("^self", "triggerTargets:s1:0")])
def test_a_dies_trigger_targets_the_player_the_plan_aims_it_at(variant: str, expected: str) -> None:
    from deepdeck_examples.effect_graph.search import Step

    net, _ = position(["Wurm", "Leech"])
    _with(net, Transition("act:me:Wurm:0", "activate", "me", "Wurm", "Wurm: sacrifice Leech",
                          provenance={"card": "Wurm", "ability": 0}))
    _with(net, Transition("trigger:me:Leech:0", "trigger", "me", "Leech", "Leech's trigger",
                          provenance={"card": "Leech", "targetPlayer": "opponent"}))
    _with(net, Transition("trigger:me:Leech:0^self", "trigger", "me", "Leech", "Leech's trigger, aimed at its controller",
                          provenance={"card": "Leech", "targetPlayer": "me"}))
    agent = AdversarialPlannerAgent(Stub())
    plan = [Step("act:me:Wurm:0"), Step("trigger:me:Leech:0" + variant)]
    assert agent._first_action(net, plan) is plan[0]
    response = asyncio.run(agent.make_decision(_player_target_choice(LEECH)))
    assert response.action_id == expected and agent.counters["planned.triggerPlayer"] == 1


@pytest.mark.parametrize(("effect", "expected"), [("loseLife", "triggerTargets:s1:1"), ("gainLife", "triggerTargets:s1:0")])
def test_with_no_plan_a_target_player_is_the_opponent_unless_the_effect_helps_it(effect: str, expected: str) -> None:
    from deepdeck_examples.forge_reference import ForgeReferenceAgent

    chosen = ForgeReferenceAgent()._choose_option(_player_target_choice(_dies_trigger("Leech", effect)))
    assert chosen is not None and chosen.id == expected


@pytest.mark.parametrize(("answer", "followed"), [("pass", True), ("Zap", False)])
def test_a_proof_is_set_aside_only_for_a_card_that_hurts_it(monkeypatch: pytest.MonkeyPatch, answer: str,
                                                            followed: bool) -> None:
    """The expectimax looks a few moves ahead: its low value of a long proven line is no reason to leave
    the line, unless a card the opponent may hold is what lowers it."""
    first = (Step("setup"),)
    moves = [{"_steps": (Step("other"),), "value": 0.99, "feared": None},
             {"_steps": first, "value": 0.6, "feared": {"answer": answer, "probability": 1.0, "value": 0.6}}]
    monkeypatch.setattr(net_adversary, "Expectimax", lambda search: SimpleNamespace(
        run=lambda marking, **_: SimpleNamespace(moves=moves, seconds=0.0)))
    agent = SimpleNamespace(depth=1, expectimax_ms=1.0, margin=0.05, counters=Counter(), expectimax_ms_list=[],
                            _record=lambda result: None)
    search = SimpleNamespace(holdings=Holdings({"Zap": 1.0}, unseen=8, hand=1))
    risk = net_adversary.AdversarialPlannerAgent._hidden_risk(
        agent, search, SimpleNamespace(line=[(first, "me")]), {})  # type: ignore[arg-type]
    assert (risk is None) is followed
    assert agent.counters["pns.fearsNothing"] == followed
