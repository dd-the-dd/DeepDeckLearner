"""Cards taken at random: a card of mine discarded at random is chance (the proof wins on every card
it may be), and a move that picks a card at random any other way is played by no proof."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Node
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
HAND = {"kind": "hand", "player": ME}
GRAVEYARD = {"kind": "graveyard", "player": ME}
RANDOM = {"kind": "random"}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _spell(name: str, *effects: dict[str, Any], cost: str = "{1}") -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": cost,
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects)}]}


def _discard(count: int, *, random: bool) -> list[dict[str, Any]]:
    chance = {"selection": RANDOM} if random else {}
    return [{"kind": "chooseCards", "id": "lost", "candidates": {"kind": "cardsInZone", "zone": HAND},
             "maximum": count, "minimum": count, "player": ME, **chance},
            {"kind": "discardCards", "cards": {"kind": "decisionResult", "decisionId": "lost"}, "player": ME,
             **({"selectionProvenance": {"decisionId": "lost", **RANDOM}} if random else {})}]


def _back(*, random: bool) -> list[dict[str, Any]]:
    return [{"kind": "chooseCards", "id": "kept", "candidates": {"kind": "cardsInZone", "zone": GRAVEYARD},
             "maximum": 1, "minimum": 1, "player": ME, **({"selection": RANDOM} if random else {})},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "kept"}, "to": HAND}]


DRAW = {"kind": "drawCards", "count": _n(1), "player": ME}
SPARK = _spell("Spark", {"kind": "dealDamage", "amount": _n(3), "source": SELF,
                         "target": {"kind": "player", "player": {"kind": "opponentsOf", "player": ME}}})
PEBBLE: dict[str, Any] = {"name": "Pebble", "typeLine": "Artifact", "manaCost": "{9}", "rules": []}
DECK = [SPARK, PEBBLE,
        _spell("Fumble", DRAW, *_discard(1, random=True)), _spell("Sift", DRAW, *_discard(1, random=False)),
        _spell("Drop", *_discard(1, random=True), DRAW),
        _spell("Grope", *_back(random=True)), _spell("Recall", *_back(random=False))]


def _position(card: str, hand: list[str], graveyard: list[str] | None = None) -> tuple[Any, dict[str, float]]:
    """`card` and `hand` in hand with mana for it and for a Spark, one Pebble to draw, the
    opponent at 3: only a Spark wins."""
    net = build_petri_net(DECK, [PEBBLE])
    cards, buried = [card, *hand], graveyard or []
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"startLife:opponent": 3, "hand:me": len(cards), "mana:me": 2, "mana:me:C": 2,
                    **{f"hand:me:{name}": cards.count(name) for name in cards},
                    "gy:me": len(buried), **{f"gy:me:{name}": buried.count(name) for name in buried},
                    "lib:me": 1, "libSize:me": 1, "libSeen:me": 1, "lib:me:Pebble": 1,
                    "lib:opponent": 9, "libSize:opponent": 9})
    return net, marking


def _proven(card: str, hand: list[str], graveyard: list[str] | None = None) -> bool:
    net, marking = _position(card, hand, graveyard)
    return bool(AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=20).status == "proven")


def test_a_card_discarded_at_random_is_chance() -> None:
    net, marking = _position("Fumble", ["Spark"])
    marking.update({"discardReq:me:random": 1, "hand:me": 2, "hand:me:Fumble": 0, "hand:me:Pebble": 1})
    search = AndOrSearch(net, "me")
    node = Node(net.settle(marking), mine=True)
    children = search._chance(node, search.my_children(node))
    assert len(children) == 1 and children[0][1].outcomes is not None
    lost = {net.transitions[steps[-1].transition].card for steps, _ in children[0][1].outcomes}
    assert lost == {"Spark", "Pebble"}


def test_a_discard_of_my_choice_stays_mine() -> None:
    net, _ = _position("Sift", ["Spark"])
    assert not any(t.provenance.get("random") for t in net.transitions.values()
                   if t.provenance.get("request") == "discardReq:me")
    assert "averaged" not in net.transitions["cast:me:Sift"].provenance


@pytest.mark.parametrize("card", ["Grope", "Drop"])
def test_no_proof_plays_another_pick_at_random(card: str) -> None:
    net, _ = _position(card, ["Pebble"])
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.side == "me" and t.card == card]
    assert casts and all(t.provenance.get("averaged") for t in casts)


def test_a_random_pick_in_the_graveyard_finds_no_win() -> None:
    assert _proven("Recall", [], ["Spark", "Pebble"])
    assert not _proven("Grope", [], ["Spark", "Pebble"])


def test_as_many_cards_go_as_were_picked_at_random() -> None:
    net = build_petri_net([PEBBLE, _spell("Tumble", *_discard(2, random=True))], [PEBBLE])
    after = net.settle(net.fire({**initial_marking(net, active="me", step="main1"), "hand:me": 3, "hand:me:Tumble": 1,
                                 "hand:me:Pebble": 2, "mana:me": 1, "mana:me:C": 1}, "cast:me:Tumble"))
    assert after["discardReq:me:random"] == 2
