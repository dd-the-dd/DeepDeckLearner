"""Delve, and "target player draws three, then discards two unless they discard a land", read
from hand-built Engine IR: a delve cast exiles cards of the graveyard for its generic cost, and
the discard is a request on the target player, resolved card by card after the draws."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "targetPlayer"}
LURKER: dict[str, Any] = {  # a 5/5 for {6}{B} with delve
    "name": "Lurker", "typeLine": "Creature — Fish", "manaCost": "{6}{B}", "power": "5", "toughness": "5",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "delve"}}],
}
STUDY: dict[str, Any] = {  # target player draws three, then discards two unless they discard a land
    "name": "Study", "typeLine": "Sorcery", "manaCost": "{2}{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players"}}]},
               "effects": [
                   {"kind": "drawCards", "count": {"kind": "integer", "value": 3}, "player": TARGET},
                   {"kind": "tryPayCost", "id": "unless1", "player": TARGET,
                    "cost": {"kind": "discardCard", "where": {"kind": "cardTypeContains", "value": "Land"}}},
                   {"kind": "conditional", "else": [],
                    "condition": {"kind": "costWasPaid", "decisionId": "unless1", "required": True, "value": False},
                    "then": [{"kind": "discardCards", "count": {"kind": "integer", "value": 2}, "player": TARGET}]}]}],
}
HEAP: dict[str, Any] = {"name": "Heap", "typeLine": "Instant", "manaCost": "{1}", "rules": []}
MIRE: dict[str, Any] = {"name": "Mire", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}


def test_a_delve_creature_is_cast_for_two_mana_by_exiling_five_cards() -> None:
    net = build_petri_net([LURKER] * 4 + [HEAP] * 8 + [MIRE] * 8)
    variants = sorted(t for t in net.transitions if t.startswith("cast:me:Lurker+delve") and "@gen:" not in t)
    assert len(variants) == 6  # one per card its generic cost {6} can take
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Lurker": 1, "gy:me": 5, "mana:me": 2, "mana:me:B": 2})
    enabled = {t.id for t in net.enabled_transitions(marking) if t.id.startswith("cast:me:Lurker") and "@gen:" not in t.id}
    assert enabled == {"cast:me:Lurker+delve5"}  # {1}{B} left to pay; six cards are not there
    after = net.settle(net.fire(marking, "cast:me:Lurker+delve5"))
    assert after["exile:me"] == 5 and not after.get("gy:me") and not after.get("mana:me")


def test_delve_names_a_card_with_a_use_in_the_graveyard() -> None:
    # a card a move takes from the graveyard by name (a flashback spell) is exiled by name, the
    # others unnamed: the last card left to exile among them is that one
    echo = {"name": "Echo", "typeLine": "Sorcery", "manaCost": "{1}",
            "rules": [{"kind": "keywordAbility", "source": SELF,
                       "ability": {"kind": "flashback", "cost": {"kind": "payMana", "manaCost": "{2}"}}}]}
    net = build_petri_net([LURKER] * 4 + [echo] * 8 + [MIRE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Lurker": 1, "gy:me": 5, "gy:me:Echo": 1, "mana:me": 2, "mana:me:B": 2})
    marking = net.settle(net.fire(marking, "cast:me:Lurker+delve5"))
    assert marking["delveReq:me"] == 5  # the exiles are my choice while a card with a use is there
    assert not any(t.kind == "pass" for t in net.enabled_transitions(marking))  # they come first
    for _ in range(4):
        marking = net.settle(net.fire(marking, "delve:me:spare?"))
    assert {t.id for t in net.enabled_transitions(marking) if t.kind == "delve"} == {"delve:me:Echo"}
    marking = net.settle(net.fire(marking, "delve:me:Echo"))
    assert marking["exile:me"] == 5 and not marking.get("gy:me") and not marking.get("gy:me:Echo")


def test_the_delve_exiles_come_before_the_triggers_of_the_creature_entering() -> None:
    # an Aura in the graveyard may return onto a big creature that enters: the cards exiled pay for
    # the spell, so the trigger, declined or not, waits for them (declined first, it was the
    # search's only move and the Aura never came back)
    you = {"kind": "controllerOf", "object": SELF}
    creature = {"kind": "cardTypeContains", "value": "Creature"}
    ember = {"name": "Ember", "typeLine": "Enchantment — Aura", "manaCost": "{1}{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": creature}},
        {"kind": "staticAbility", "source": SELF,
         "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
         "modifiers": [{"kind": "grantKeyword", "keyword": "haste",
                        "objects": {"kind": "attachedPermanent", "attachment": SELF}}]},
        {"kind": "triggeredAbility", "source": SELF, "triggerZone": "graveyard",
         "event": {"kind": "permanentEntered", "anyController": True, "where": creature},
         "effects": [{"kind": "optionalEffects", "player": you, "effects": [
             {"kind": "moveCards", "cards": SELF, "bind": "back", "from": {"kind": "graveyard", "player": you},
              "to": {"kind": "battlefield", "player": you, "tapped": False}},
             {"kind": "attachPermanent", "attachment": {"kind": "boundObjects", "binding": "back"},
              "to": {"kind": "observedEventObject", "event": "permanentEntered"}}]}]}]}
    net = build_petri_net([LURKER] * 4 + [ember] * 4 + [HEAP] * 8 + [MIRE] * 8, [HEAP] * 20)
    marking = initial_marking(net, active="me", step="main1", life=5)
    marking.update({"hand:me": 1, "hand:me:Lurker": 1, "gy:me": 6, "gy:me:Ember": 1, "mana:me": 2, "mana:me:B": 2,
                    "lib:me": 5, "lib:me:Mire": 5, "lib:opponent": 20, "lib:opponent:Heap": 20})
    search = AndOrSearch(net, "me")
    paying = search.my_moves.settle(net.fire(marking, "cast:me:Lurker+delve5"))
    assert paying["delveReq:me"] == 5 and any(paying.get(p) for p in net.places if p.startswith("trig:me:Ember"))
    assert {net.transitions[steps[-1].transition].kind for steps, _ in search.my_moves.moves(paying)} == {"delve"}
    result = search.prove(marking, max_nodes=2000, max_seconds=20)
    assert result.status == "proven"  # the Aura returns: 5 hasty damage against no blocker


def test_the_discards_come_after_the_draws_and_name_a_drawn_card() -> None:
    net = build_petri_net([STUDY] * 4 + [HEAP] * 8 + [MIRE] * 8)
    cast = net.transitions["cast:me:Study^self"]
    assert [p for p, _ in cast.inputs if p == "hand:me"] == ["hand:me"]  # the card itself, no discard at cast
    assert not [p for p, _ in net.transitions["cast:me:Study"].outputs if p.startswith("discard") and p.endswith(":me")]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Study": 1, "mana:me": 3, "mana:me:U": 3,
                    "lib:me": 3, "lib:me:Heap": 3, "libSize:me": 3})
    marking = net.settle(net.fire(marking, cast))
    request = next(p for p in marking if p.startswith("discardUnless:") and marking[p])
    discards = [t.id for t in net.enabled_transitions(marking) if t.kind == "discard"]
    assert discards == [] and marking["drawReq:me"] == 3  # nothing is discarded before the draws
    for _ in range(3):
        marking = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "draw")))
    assert marking["hand:me:Heap"] == 3
    heap = next(t for t in net.enabled_transitions(marking) if t.kind == "discard" and t.provenance.get("discards") == "Heap"
                and not t.provenance.get("instead"))
    for _ in range(2):
        marking = net.settle(net.fire(marking, heap))
    assert marking["gy:me:Heap"] == 2 and marking["hand:me:Heap"] == 1 and marking["discarded:me"] == 2
    assert not marking.get(request)


def test_a_land_discarded_instead_of_two_cards() -> None:
    net = build_petri_net([STUDY] * 4 + [HEAP] * 8 + [MIRE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Heap": 2, "hand:me:Mire": 1, "discardUnless:Study@rules[0].effects[2].then[0]:me": 2})
    moves = {t.id: t for t in net.enabled_transitions(marking) if t.kind == "discard"}
    instead = [t for t in moves.values() if t.provenance.get("instead")]
    assert [t.provenance["discards"] for t in instead] == ["Mire"]  # a land only
    after = net.settle(net.fire(marking, instead[0]))
    assert after["hand:me"] == 2 and after["hand:me:Heap"] == 2 and after["gy:me:Mire"] == 1
    assert not after.get("discardUnless:Study@rules[0].effects[2].then[0]:me")
    # once a card of the two is discarded, the way out is gone
    one = next(t for t in moves.values() if t.provenance.get("discards") == "Heap" and not t.provenance.get("instead"))
    after = net.settle(net.fire(marking, one))
    assert not any(t.provenance.get("instead") for t in net.enabled_transitions(after) if t.kind == "discard")


def test_a_discard_aimed_at_the_opponent_takes_only_their_hand() -> None:
    net = build_petri_net([STUDY] * 4 + [HEAP] * 8 + [MIRE] * 8, [HEAP] * 20)
    cast = net.transitions["cast:me:Study"]
    assert [p for p, _ in cast.outputs if p.startswith("discardUnless:")] == \
        ["discardUnless:Study@rules[0].effects[2].then[0]:opponent"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Study": 1, "hand:me:Heap": 1, "mana:me": 3, "mana:me:U": 3,
                    "hand:opponent": 1, "lib:opponent": 5, "libSize:opponent": 5})
    after = net.settle(net.fire(marking, cast))
    assert after["hand:me"] == 1 and after["hand:me:Heap"] == 1  # my hand is untouched
    assert after.get("drawReq:opponent") == 3


def test_my_own_discard_of_two_comes_after_the_draws_and_names_the_cards() -> None:
    # "draw two cards, then discard two cards": the cards discarded leave the hand by name (kept
    # there, a card discarded could still be cast), and a drawn card may be one of them
    you = {"kind": "controllerOf", "object": SELF}
    two = {"kind": "integer", "value": 2}
    sift = {"name": "Sift", "typeLine": "Sorcery", "manaCost": "{U}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "drawCards", "count": two, "player": you},
                                                             {"kind": "discardCards", "count": two, "player": you}]}]}
    net = build_petri_net([sift] * 4 + [HEAP] * 8 + [MIRE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Sift": 1, "hand:me:Heap": 1, "mana:me": 1, "mana:me:U": 1,
                    "lib:me": 2, "lib:me:Mire": 2, "libSize:me": 2})
    marking = net.settle(net.fire(marking, "cast:me:Sift"))
    for _ in range(2):
        assert not any(t.kind == "discard" for t in net.enabled_transitions(marking))  # the draws first
        marking = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "draw")))
    assert {t.kind for t in net.enabled_transitions(marking)} == {"discard"}
    for card in ("Heap", "Mire"):
        marking = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking)
                                                    if t.provenance.get("discards") == card)))
    assert marking["hand:me"] == 1 and marking["hand:me:Mire"] == 1 and not marking.get("hand:me:Heap")
    assert marking["gy:me:Heap"] == 1 and marking["gy:me:Mire"] == 1
