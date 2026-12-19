"""Another player's card put onto my battlefield, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
BORROW_GRAVE: dict[str, Any] = {  # put target creature card from an opponent's graveyard onto the battlefield
    # under your control; it gains haste until end of turn
    "name": "Borrow Grave", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "card", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "cards", "where": CREATURE, "zone": {"kind": "anyGraveyard"},
                                   "owner": {"kind": "opponentsOf", "player": CONTROLLER}}}]},
               "effects": [
                   {"kind": "moveCards", "bind": "moved", "cards": {"kind": "chosenTargets", "id": "card"},
                    "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}},
                   {"kind": "grantKeyword", "keyword": "haste", "duration": {"kind": "untilEndOfCurrentTurn"},
                    "object": {"kind": "singleBoundObject", "binding": "moved"}}]}],
}


def test_a_card_from_an_opponents_graveyard_enters_under_my_control_with_haste() -> None:
    net = build_petri_net([BORROW_GRAVE] * 20, [BEAR] * 20)
    assert not any(t.id.startswith("cast:me:Borrow Grave") and "gy:me:Bear" in dict(t.inputs)
                   for t in net.transitions.values())  # never a card of my own graveyard
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"gy:opponent": 1, "gy:opponent:Bear": 1, "hand:me": 1, "hand:me:Borrow Grave": 1,
                    "mana:me": 1, "mana:me:B": 1})
    marking = net.settle(net.fire(marking, "cast:me:Borrow Grave:Bear"))
    assert marking["bf:me:stolen:Bear"] == 1 and not marking.get("gy:opponent:Bear")  # ready: it has haste
    assert marking["creatures:me"] == 1 and "attack:me:stolen:Bear" in net.transitions
