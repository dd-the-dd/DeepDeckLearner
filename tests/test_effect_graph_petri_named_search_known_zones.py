""""Choose a card name; search target opponent's graveyard, hand and library for up to four
cards with that name and exile them; they shuffle, then draw a card for each one exiled from their
hand", when their hand or library is known: one move per zone that holds a known copy of the
name, exiling greedily from that zone on (hand, library, graveyard), from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

AIMED = {"kind": "chosenTarget", "id": "targetPlayer"}
NAMED = {"kind": "chosenCardName", "decisionId": "cardName"}
SEARCH: dict[str, Any] = {"name": "Search", "typeLine": "Sorcery", "manaCost": "{1}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {
            "kind": "players", "where": {"kind": "isOpponentOf", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}}]},
    "effects": [
        {"kind": "chooseCardName", "id": "cardName", "player": {"kind": "controllerOf", "object": {"kind": "self"}}},
        {"kind": "chooseCards", "id": "searched", "minimum": 0, "maximum": 4,
         "player": {"kind": "controllerOf", "object": {"kind": "self"}},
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


def _net() -> Any:
    return build_petri_net([SEARCH] * 10, [OX] * 10 + [ELK] * 10)


def _marking(net: Any, **zones: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", library=3)
    marking.update({"hand:me": 1, "hand:me:Search": 1, "mana:me": 1, "mana:me:C": 1, **zones})
    return marking


def test_naming_a_card_known_in_their_library_exiles_its_copies_and_shuffles() -> None:
    net = _net()
    move = net.transitions["cast:me:Search#named:Ox@lib"]
    assert move.provenance.get("approximate") and any(p == "approxNamedSearch" for p, _ in move.outputs)
    # their library known whole, top first: Ox, Elk, Ox
    marking = _marking(net, **{"lib:opponent:Ox": 2, "lib:opponent:Elk": 1, "libSeen:opponent": 3,
                               "known:opponent": 3, "top:opponent:1:Ox": 1, "top:opponent:2:Elk": 1,
                               "top:opponent:3:Ox": 1})
    after = net.fire(marking, move)
    assert after.get("exile:opponent:Ox") == 2 and after.get("exile:opponent") == 2
    assert not after.get("lib:opponent:Ox") and after.get("lib:opponent") == 1 and after.get("libOut:opponent") == 2
    assert after.get("lib:opponent:Elk") == 1 and not after.get("drawReq:opponent")
    # shuffled: nothing known on top any more
    assert not after.get("known:opponent") and not after.get("libSeen:opponent")
    assert not any(after.get(f"top:opponent:{depth}:{name}") for depth in (1, 2, 3) for name in ("Ox", "Elk"))


def test_a_name_not_in_their_known_library_has_no_library_move() -> None:
    net = _net()
    marking = _marking(net, **{"lib:opponent:Elk": 3, "libSeen:opponent": 3})
    assert not net.enabled(marking, net.transitions["cast:me:Search#named:Ox@lib"])
    assert net.enabled(marking, net.transitions["cast:me:Search#named:Elk@lib"])


def test_copies_known_in_their_hand_go_first_then_the_library_and_they_draw_for_the_hand() -> None:
    net = _net()
    marking = _marking(net, **{"hand:opponent": 4, "hand:opponent:Ox": 3, "lib:opponent:Ox": 2,
                               "libSeen:opponent": 3})
    after = net.fire(marking, "cast:me:Search#named:Ox@hand")
    assert after.get("exile:opponent:Ox") == 4  # up to four: three from the hand, one from the library
    assert not after.get("hand:opponent:Ox") and after.get("hand:opponent") == 1
    assert after.get("lib:opponent:Ox") == 1 and after.get("lib:opponent") == 2
    assert after.get("drawReq:opponent") == 3


def test_a_copy_that_may_have_been_milled_is_not_found_in_the_library() -> None:
    net = _net()
    find = net.transitions["cast:me:Search#named:Ox@lib"]
    # an Ox and an Elk, in an order I do not know: once one is milled, the card left may be the Elk
    milled = _marking(net, **{"lib:opponent": 1, "lib:opponent:Ox": 1, "lib:opponent:Elk": 1})
    assert not net.enabled(milled, find)
    # two Oxen and an Elk, one card milled: one Ox is surely left
    marking = _marking(net, **{"lib:opponent": 2, "lib:opponent:Ox": 2, "lib:opponent:Elk": 1})
    after = net.fire(marking, find)
    assert after.get("exile:opponent:Ox") == 1 and after.get("lib:opponent") == 1
    # after three copies of the hand too: no card is taken out of the library that may not be an Ox
    from_hand = _marking(net, **{"lib:opponent": 1, "lib:opponent:Ox": 1, "lib:opponent:Elk": 1,
                                 "hand:opponent": 3, "hand:opponent:Ox": 3})
    after = net.fire(from_hand, "cast:me:Search#named:Ox@hand")
    assert after.get("exile:opponent:Ox") == 3 and after.get("lib:opponent") == 1
