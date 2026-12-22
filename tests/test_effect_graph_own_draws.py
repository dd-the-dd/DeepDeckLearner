"""My own draws: seeing my library says which cards are left, not their order. A draw is certain
when the top card is known or one card name is left, mine to choose among the cards I looked at
and put back in the order I like, and chance otherwise. The same for the cards a mill, a pick
among the cards looked at or a reveal takes."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Node
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
LIBRARY = {"kind": "library", "player": ME}
LOOKED = {"kind": "boundObjects", "binding": "looked"}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _spell(name: str, *effects: dict[str, Any], cost: str = "{1}") -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": cost,
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects)}]}


def _look(count: int) -> dict[str, Any]:
    return {"kind": "lookAtTopCards", "bind": "looked", "count": _n(count), "zone": LIBRARY}


def _put_back(objects: dict[str, Any], where: str, name: str = "order") -> list[dict[str, Any]]:
    return [{"kind": "chooseOrder", "id": name, "objects": objects, "player": ME},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": name},
             "order": {"kind": "decisionOrder", "decisionId": name}, "to": {**LIBRARY, "position": where}}]


def _draw(count: int) -> dict[str, Any]:
    return {"kind": "drawCards", "count": _n(count), "player": ME}


SPARK = _spell("Spark", {"kind": "dealDamage", "amount": _n(3), "source": SELF,
                         "target": {"kind": "player", "player": {"kind": "opponentsOf", "player": ME}}})
PEBBLE: dict[str, Any] = {"name": "Pebble", "typeLine": "Artifact", "manaCost": "{9}", "rules": []}
STUDY = _spell("Study", _draw(1))
SORT = _spell("Sort", _look(2), *_put_back(LOOKED, "top"), _draw(1))  # the top two in any order, draw
SINK = _spell("Sink", _look(2), *_put_back(LOOKED, "bottom"), _draw(1))  # to the bottom, draw
LATE = _spell("Late", _draw(1), _look(2), *_put_back(LOOKED, "top"))  # the draw comes first
PEER = _spell(  # scry 2, then draw
    "Peer", _look(2),
    {"kind": "chooseCards", "id": "down", "from": LOOKED, "minimum": _n(0), "maximum": _n(2), "player": ME},
    *_put_back({"kind": "decisionResult", "decisionId": "down"}, "bottom", "downOrder"),
    *_put_back({"kind": "setDifference", "left": LOOKED, "right": {"kind": "decisionResult", "decisionId": "down"}}, "top"),
    _draw(1))
TAKE = _spell(  # one of the top two into my hand, the other to the bottom
    "Take", _look(2),
    {"kind": "chooseCards", "id": "kept", "from": LOOKED, "count": _n(1), "player": ME},
    {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "kept"}, "to": {"kind": "hand", "player": ME}},
    {"kind": "moveCards", "cards": {"kind": "setDifference", "left": LOOKED,
                                    "right": {"kind": "decisionResult", "decisionId": "kept"}},
     "to": {**LIBRARY, "position": "bottom"}})
GRIND = _spell("Grind", {"kind": "mill", "count": _n(1), "player": ME})
DIG = _spell(  # reveal cards until one named like a Spark (a sorcery) is found, into my hand
    "Dig", {"kind": "revealFromTopUntilCount", "bind": "shown", "count": _n(1), "zone": LIBRARY,
            "where": {"kind": "cardTypeContains", "value": "Sorcery"}},
    {"kind": "moveCards", "cards": {"kind": "boundObjects", "binding": "shown"}, "to": {"kind": "hand", "player": ME}})
DECK = [SPARK, PEBBLE, STUDY, SORT, SINK, LATE, PEER, TAKE, GRIND, DIG]


def _position(card: str, library: list[str], *, known: int = 0, seen: bool = True) -> tuple[Any, dict[str, float]]:
    """`card` in hand with mana for it and for a Spark, the opponent at 3: only a Spark wins.
    `library`: top first, the first `known` cards known in their order, all of them seen."""
    net = build_petri_net(DECK, [PEBBLE])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"startLife:opponent": 3, "hand:me": 1, f"hand:me:{card}": 1, "mana:me": 2, "mana:me:C": 2,
                    "lib:me": len(library), "libSize:me": len(library), "libSeen:me": len(library) if seen else 0,
                    "lib:opponent": 9, "libSize:opponent": 9,
                    **{f"lib:me:{name}": library.count(name) for name in library}, "known:me": known,
                    **{f"top:me:{i + 1}:{name}": 1 for i, name in enumerate(library[:known])}})
    return net, marking


def _proven(card: str, library: list[str], *, known: int = 0) -> bool:
    net, marking = _position(card, library, known=known)
    return bool(AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=20).status == "proven")


def test_a_library_seen_whole_is_not_one_i_ordered() -> None:
    assert not _proven("Study", ["Pebble", "Spark"])  # was proven: the draw taken as my choice
    assert _proven("Study", ["Spark", "Pebble"], known=2)  # the order is given
    assert not _proven("Study", ["Pebble", "Spark"], known=2)
    assert _proven("Study", ["Spark", "Spark"])  # every card left is the same


@pytest.mark.parametrize("card", ["Sort", "Peer"])
def test_the_cards_i_look_at_and_put_back_are_drawn_in_the_order_i_like(card: str) -> None:
    assert _proven(card, ["Pebble", "Spark"])  # the whole library looked at
    assert _proven(card, ["Pebble", "Spark", "Pebble"], known=3)  # the top two known, whatever is under
    assert not _proven(card, ["Pebble", "Pebble", "Spark"], known=3)  # the Spark is under the two
    assert not _proven(card, ["Pebble", "Spark", "Pebble"])  # which two I see is not known


def test_an_order_of_the_bottom_or_after_the_draw_chooses_no_draw() -> None:
    assert not _proven("Sink", ["Spark", "Pebble", "Pebble"], known=3)  # the Spark goes to the bottom
    assert not _proven("Late", ["Pebble", "Spark"])
    assert not _proven("Late", ["Pebble", "Spark"], known=2)


def test_the_cards_under_those_i_ordered_stay_known() -> None:
    net, marking = _position("Sort", ["Pebble", "Spark", "Study", "Pebble"], known=3)
    after = net.fire(marking, "cast:me:Sort@top")
    assert after["ordered:me"] == 2 and after["ordered:me:Spark"] == after["ordered:me:Pebble"] == 1
    assert after["known:me"] == after["top:me:1:Study"] == 1
    drawn = []
    for _ in range(3):
        after["drawReq:me"] = 1
        drawn.append(sorted(t.id for t in net.enabled_transitions(after) if t.kind == "draw"))
        after = net.fire(after, drawn[-1][0])
    assert drawn == [["draw:me:Pebble@ordered", "draw:me:Spark@ordered"], ["draw:me:Spark@ordered"], ["draw:me:Study@top"]]


def test_one_way_of_a_look_is_open_at_a_time() -> None:
    for library, known, ordered in ((["Pebble", "Spark"], 0, {}), (["Pebble", "Spark", "Study"], 3, {}),
                                    (["Pebble", "Spark", "Study"], 1, {}), (["Pebble", "Spark", "Study"], 0, {}),
                                    (["Pebble", "Spark", "Study"], 0, {"ordered:me": 2, "ordered:me:Spark": 2}),
                                    (["Pebble", "Spark", "Study"], 1, {"ordered:me": 1, "ordered:me:Spark": 1})):
        net, marking = _position("Sort", library, known=known)
        ways = [t.id for t in net.enabled_transitions({**marking, **ordered}) if t.kind == "cast"]
        assert len(ways) == 1, ways


def test_past_the_known_cards_a_draw_is_chance() -> None:
    net, marking = _position("Study", ["Pebble"] * 2 + ["Spark", "Pebble"], known=2)
    marking["drawReq:me"] = 3
    for _ in range(2):
        marking = net.fire(marking, "draw:me:Pebble@top")
    root = Node(net.settle(marking), mine=True)
    search = AndOrSearch(net, "me")
    chance = [c for _, c in search._chance(root, search.my_children(root)) if c.outcomes is not None]
    assert len(chance) == 1 and not chance[0].mine
    assert {net.transitions[s[-1].transition].card for s, _ in chance[0].outcomes or []} == {"Spark", "Pebble"}


def test_a_pick_among_the_cards_looked_at_is_one_of_them() -> None:
    assert _proven("Take", ["Pebble", "Spark"])  # the whole library looked at
    assert _proven("Take", ["Pebble", "Spark", "Pebble"], known=2)
    assert not _proven("Take", ["Pebble", "Pebble", "Spark"], known=3)
    assert not _proven("Take", ["Pebble", "Pebble", "Spark"])


def test_a_card_milled_from_those_i_ordered_is_not_named_and_forgets_the_order() -> None:
    net, marking = _position("Grind", ["Pebble", "Spark", "Study"], known=1)
    named = next(t for t in net.enabled_transitions(marking) if t.card == "Grind")
    assert net.fire(marking, named)["gy:me:Pebble"] == 1  # the known top card
    marking.update({"known:me": 0, "top:me:1:Pebble": 0, "ordered:me": 2, "ordered:me:Pebble": 1, "ordered:me:Spark": 1})
    ways = [t for t in net.enabled_transitions(marking) if t.card == "Grind"]
    assert [t.id for t in ways] == [f"{named.id}@ordered"]
    after = net.fire(marking, ways[0])
    assert after["lib:me"] == 2 and not after.get("ordered:me") and not after.get("gy:me:Pebble")
    assert not after.get("gy:me:Spark")


def test_a_library_of_copies_that_may_be_left_mills_no_name() -> None:
    net, marking = _position("Grind", ["Pebble", "Pebble"])
    grind = next(t for t in net.enabled_transitions(marking) if t.card == "Grind")
    assert net.fire(marking, grind)["gy:me:Pebble"] == 1  # every card left is a Pebble
    marking["lib:me:Spark"] = 1  # one of the three was milled before, which one is not known
    assert not net.fire(marking, grind).get("gy:me:Pebble")


def test_no_proof_plays_a_reveal_counted_on_average() -> None:
    net, marking = _position("Dig", ["Pebble", "Spark"])
    assert net.transitions["cast:me:Dig"].provenance["averaged"]
    search, root = AndOrSearch(net, "me"), Node(net.settle(marking), mine=True)

    def played(averaged: bool) -> set[str | None]:
        return {net.transitions[steps[-1].transition].card for steps, _ in search.my_children(root, averaged=averaged)}
    assert "Dig" not in played(False) and "Dig" in played(True)


def test_a_card_i_cannot_name_may_be_drawn() -> None:
    net, marking = _position("Study", ["Spark", "Spark"])
    assert not net.enabled({**marking, "drawReq:me": 1}, net.transitions["draw:me@unnamed"])
    marking.update({"lib:me": 3, "libSize:me": 3})
    assert net.enabled({**marking, "drawReq:me": 1}, net.transitions["draw:me@unnamed"])
    assert AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=20).status != "proven"
