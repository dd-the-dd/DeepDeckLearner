"""A turn played to its end for the odds of winning in it (`TurnTree.fougue`, `TurnTreeAgent._all_in`): the first spell of a
long chain is worth nothing by itself, and no two of them win. Hand-built Engine IR."""

from __future__ import annotations

import asyncio
from collections import Counter

from test_net_adversary import THEM, WURM
from test_temporary_worth import RITUAL, STORM, SWAMP, YOU, number, played, spell, table

from deepdeck_examples.effect_graph.petri_ir import _main_deck

PONDER = spell("Study", "{B}", {"kind": "drawCards", "count": number(2), "player": YOU})
HAND = [RITUAL, RITUAL, PONDER]
CHAIN = [RITUAL] * 10 + [PONDER] * 8 + [STORM] * 4 + [SWAMP] * 8


def test_a_chain_that_draws_into_its_finisher_is_started() -> None:
    agent, asked = table(HAND, lands=1, library=CHAIN, seconds=6.0)
    # (they win next turn: nothing to wait for)
    asked.game.raw["players"][0]["life"] = 1
    asked.game.raw["players"][1]["battlefield"] = [
        {"instanceId": f"w{i}", "controller": THEM, "tapped": False, "definition": {**WURM}} for i in range(3)]
    assert played(agent, asked) == "Cast Ritual"
    assert agent.value_counters["allIn.won"] and agent.value_counters["allIn.scored"]
    assert "everything this turn: won" in str((agent.last_decision_explanation or {}).get("reason"))


def test_the_mana_comes_first_then_what_draws() -> None:
    agent, asked = table(HAND, lands=1, library=CHAIN, seconds=2.0)
    asyncio.run(agent.make_decision(asked))
    seat = agent._seat(asked)
    tree, root = agent._tree(seat, asked), seat.net.settle(seat.marking)
    tree.compte(root)
    tree.e.deadline, tree.root, tree.ecart = None, root, 0.0
    tree.gout, tree.passees, tree.arret = {}, set(), None
    order, m = [], root
    for _ in range(3):
        x = tree.fougue(tree.e.seat("me"), m, "me")
        order.append(x[0])
        m = x[2]
    assert order == ["cast:me:Ritual", "cast:me:Ritual", "cast:me:Study"]


def test_with_no_way_to_win_this_turn_nothing_changes() -> None:
    library = [c for c in CHAIN if c is not STORM]
    agent, asked = table(HAND, lands=1, library=library, seconds=3.0)
    asyncio.run(agent.make_decision(asked))
    assert agent.value_counters["allIn.played"] and not agent.value_counters["allIn.scored"]


def test_a_deck_dealt_card_by_card_is_not_counted_by_its_quantities() -> None:
    listed = [{**RITUAL, "quantity": 4}, {**SWAMP, "quantity": 9}, {**STORM, "quantity": 1}]
    dealt = [{**c, "id": f"{c['name']}{i}"} for c in listed for i in range(c["quantity"])]
    for deck in (listed, dealt, [{k: v for k, v in c.items() if k != "quantity"} for c in dealt]):
        assert Counter(c["name"] for c in _main_deck(deck)) == {"Ritual": 4, "Swamp": 9, "Storm": 1}
