"""The cards the opponent draws are not mine to choose: a proof answers every card its draw may
give, a card its list does not hold included, and names no card I have not seen it draw."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Node
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

AIMED = {"kind": "chosenTarget", "id": "targetPlayer"}
NAMED = {"kind": "chosenCardName", "decisionId": "cardName"}
MINE = {"kind": "controllerOf", "object": {"kind": "self"}}
# choose a card name, exile up to four cards with that name from their graveyard, hand and
# library; they draw a card for each one exiled from their hand
SEARCH: dict[str, Any] = {"name": "Search", "typeLine": "Sorcery", "manaCost": "{1}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {
            "kind": "players", "where": {"kind": "isOpponentOf", "player": MINE}}}]},
    "effects": [
        {"kind": "chooseCardName", "id": "cardName", "player": MINE},
        {"kind": "chooseCards", "id": "searched", "minimum": 0, "maximum": 4, "player": MINE,
         "from": {"kind": "union", "sets": [{"kind": "cardsInZone", "where": NAMED, "zone": {"kind": zone, "player": AIMED}}
                                            for zone in ("graveyard", "hand", "library")]}},
        {"kind": "moveCards", "bind": "exiled", "cards": {"kind": "decisionResult", "decisionId": "searched"},
         "to": {"kind": "exile", "player": AIMED}},
        {"kind": "shuffleZone", "performer": AIMED, "zone": {"kind": "library", "player": AIMED}},
        {"kind": "drawCards", "performer": AIMED, "player": AIMED,
         "count": {"kind": "countObjects", "objects": {"kind": "boundObjects", "binding": "exiled#from:hand"}}}]}]}
OX: dict[str, Any] = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2",
                      "rules": []}
ELK: dict[str, Any] = {**OX, "name": "Elk", "typeLine": "Creature — Elk"}
DIGGER: dict[str, Any] = {**OX, "name": "Digger", "rules": [{
    "kind": "keywordAbility", "source": {"kind": "self"},
    "ability": {"kind": "dredge", "count": {"kind": "integer", "value": 2}}}]}


def _position(theirs: list[dict[str, Any]], **places: float) -> tuple[Any, dict[str, float]]:
    """Search in hand with its mana, my own library seen whole. An Ox is known to be somewhere in
    their library (so the relaxed world has a way to empty it)."""
    net = build_petri_net([SEARCH, OX], theirs)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Search": 1, "mana:me": 1, "mana:me:C": 1,
                    "lib:me": 2, "libSize:me": 2, "libSeen:me": 2, "lib:me:Search": 1, "lib:me:Ox": 1,
                    "lib:opponent:Ox": 1, **places})
    return net, marking


def _proof(net: Any, marking: dict[str, float]) -> Any:
    return AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=20)


@pytest.mark.parametrize("theirs", [[OX, ELK], [OX]])
def test_a_win_that_needs_the_opponent_to_draw_the_card_i_name_is_no_proof(theirs: list[dict[str, Any]]) -> None:
    # they draw two cards I do not see, one is left: naming Ox decks them only if both are Oxen
    net, marking = _position(theirs, **{"drawReq:opponent": 2, "lib:opponent": 3, "libSize:opponent": 3})
    assert _proof(net, marking).status != "proven"


def test_naming_a_card_i_know_they_hold_is_still_a_proof() -> None:
    held = {"hand:opponent": 2, "hand:opponent:Ox": 2, "lib:opponent:Ox": 0}
    net, marking = _position([OX, ELK], **held, **{"lib:opponent": 1, "libSize:opponent": 1, "lib:opponent:Elk": 1})
    assert _proof(net, marking).status == "proven"
    # and whatever two draws bring first: one card left after them, the two Oxen shown are named
    net, marking = _position([OX, ELK], **held, **{"drawReq:opponent": 2, "lib:opponent": 3, "libSize:opponent": 3,
                                                   "lib:opponent:Elk": 3})
    assert _proof(net, marking).status == "proven"


def test_the_opponents_draw_is_a_chance_node_even_with_my_library_known() -> None:
    net, marking = _position([OX, ELK], **{"drawReq:opponent": 1, "lib:opponent": 9, "libSize:opponent": 9})
    search = AndOrSearch(net, "me")
    root = Node(net.settle(marking), mine=True)
    assert search.chosen_draw(root.marking)  # my own draws are mine to choose, theirs are not
    chance = [child for _, child in search._chance(root, search.my_children(root)) if child.outcomes is not None]
    assert len(chance) == 1 and not chance[0].mine
    drawn = [steps[-1].transition for steps, _ in chance[0].outcomes or []]
    assert set(drawn) == {"draw:opponent@unseen", "draw:opponent:Ox@unseen", "draw:opponent:Elk@unseen",
                          "draw:opponent:Ox"}  # (the last: the Ox known to be in the library)


def test_a_dredge_of_theirs_is_an_outcome_of_their_draw() -> None:
    net, marking = _position([OX, DIGGER], **{"drawReq:opponent": 1, "lib:opponent": 9, "libSize:opponent": 9,
                                              "gy:opponent": 1, "gy:opponent:Digger": 1})
    search = AndOrSearch(net, "me")
    root = Node(net.settle(marking), mine=True)
    children = search._chance(root, search.my_children(root))
    outcomes = [steps[-1].transition for _, child in children for steps, _ in child.outcomes or []]
    assert "dredge:opponent:Digger" in outcomes
    assert not [steps for steps, child in children if child.outcomes is None and "dredge" in steps[-1].transition]


def test_a_draw_that_waits_comes_before_any_other_move_of_mine() -> None:
    known = {"hand:opponent": 1, "hand:opponent:Ox": 1, "lib:opponent": 9, "libSize:opponent": 9}
    net, marking = _position([OX, ELK], **known, **{"drawReq:opponent": 1})
    search = AndOrSearch(net, "me")
    root = Node(net.settle(marking), mine=True)
    moves = search.my_children(root)
    assert any(net.transitions[steps[-1].transition].kind == "cast" for steps, _ in moves)
    assert [child.outcomes is not None for _, child in search._chance(root, moves)] == [True]
    # a draw that can go one way only is no chance, and comes first all the same
    net, marking = _position([OX, ELK], **known, **{"drawReq:opponent": 1, "libSeen:opponent": 9,
                                                    "lib:opponent:Ox": 9})
    root = Node(net.settle(marking), mine=True)
    search = AndOrSearch(net, "me")
    children = search._chance(root, search.my_children(root))
    assert [steps[-1].transition for steps, _ in children] == ["draw:opponent:Ox"]


def test_naming_a_card_counts_only_the_copies_i_know_of() -> None:
    net, marking = _position([OX, ELK], **{"hand:opponent": 1, "hand:opponent:Ox": 1, "drawReq:opponent": 1,
                                           "lib:opponent": 9, "libSize:opponent": 9, "libSeen:opponent": 0})
    after = net.fire(marking, "draw:opponent:Ox@unseen")
    assert after["hand:opponent:Ox"] == 2
    named = net.fire(after, "cast:me:Search#named:Ox@hand")
    # the one I knew in hand and the one I know in the library, not the one just drawn
    assert named["exile:opponent:Ox"] == 2 and named["drawReq:opponent"] == 1 and named["hand:opponent:Ox"] == 1
    unknown = net.fire(marking, "draw:opponent@unseen")
    assert unknown["hand:opponent"] == 2 and unknown["hand:opponent:Ox"] == 1 and unknown["lib:opponent"] == 8
    _, marking = _position([OX, ELK], **{"drawReq:opponent": 1, "lib:opponent": 9, "libSize:opponent": 9})
    hidden = net.fire(marking, "draw:opponent:Ox@unseen")
    assert not net.enabled(hidden, net.transitions["cast:me:Search#named:Ox@hand"])
