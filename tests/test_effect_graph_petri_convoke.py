"""Convoke, read from hand-built Engine IR (CR 702.51a): each creature tapped while casting the spell
pays {1} or one mana of the creature's colour. The creatures' taps are payments of the convoke
spell only, found by the search's payments."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import Mover
from deepdeck_examples.effect_graph.cast_profile import card_colors
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
GATHER: dict[str, Any] = {  # convoke; draw three cards
    "name": "Gather", "typeLine": "Sorcery", "manaCost": "{3}{G}{G}", "rules": [
        {"kind": "keywordAbility", "ability": {"kind": "convoke"}, "source": SELF},
        {"kind": "spellAbility", "source": SELF,
         "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 3}, "player": YOU}]}]}
TOLL: dict[str, Any] = {  # no convoke; draw a card
    "name": "Toll", "typeLine": "Sorcery", "manaCost": "{2}{G}", "rules": [
        {"kind": "spellAbility", "source": SELF,
         "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}]}]}
ELF: dict[str, Any] = {"name": "Elf", "typeLine": "Creature — Elf", "manaCost": "{G}", "power": "1",
                       "toughness": "1", "rules": []}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}


def _position() -> tuple[Any, dict[str, float]]:
    net = build_petri_net([GATHER] * 4 + [TOLL] * 4 + [ELF] * 20 + [FOREST] * 20, [ELF] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Gather": 1, "hand:me:Toll": 1, "bf:me:Forest": 2, "lands:me": 2,
                    "bf:me:Elf": 3, "new:me:Elf": 2, "creatures:me": 5, "perms:me": 7})
    return net, marking


def test_two_lands_and_five_green_creatures_cast_a_convoke_spell() -> None:
    net, marking = _position()
    cast = net.transitions["cast:me:Gather"]
    assert cast.provenance.get("convoke") and not net.enabled(marking, cast)
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    payment = mover.with_mana(marking, cast)
    assert payment is not None
    taps = [s.transition for s in payment]
    assert sum(t.startswith("mana:me:Forest") for t in taps) == 2
    assert sum(t.startswith("convoke:me:Elf") for t in taps) == 3  # the sick ones may be tapped too
    current = marking
    for tap in taps:
        current = net.fire(current, tap)
    after = net.fire(current, cast)
    assert after["drawReq:me"] == 3 and after["tapped:me:Elf"] == 3 and after["tapped:me:Forest"] == 2
    assert not any(v for p, v in after.items() if p.startswith("cvk:"))  # the cast spends the credit
    # every way to pay: lands and creatures, or creatures alone for the generic part
    assert any(sum(s.transition.startswith("convoke:") for s in p) == 5 for p in mover.payments(marking, cast))


def test_each_creature_tapped_pays_one_mana_of_the_cost() -> None:
    # as the Engine counts them: a creature pays {1} or a pip of its colour, never a mana the cost
    # no longer asks (its `convokeCount` is at most the cost's symbols, each creature paying one)
    net, marking = _position()
    cast = net.transitions["cast:me:Gather"]
    exact = marking
    for tap in ["convoke:me:Elf:G@bf", "convoke:me:Elf:G@bf", "convoke:me:Elf@bf", "convoke:me:Elf@new",
                "convoke:me:Elf@new"]:
        exact = net.fire(exact, tap)
    assert net.enabled(exact, cast)  # two creatures for the pips, three for {3}
    wasted = marking
    for tap in ["convoke:me:Elf:G@bf", "convoke:me:Elf:G@bf", "convoke:me:Elf:G@bf", "convoke:me:Elf@new",
                "convoke:me:Elf@new", "mana:me:Forest:type:G"]:
        wasted = net.fire(wasted, tap)
    assert not net.enabled(wasted, cast)  # a third creature for {G}: the spell has two {G}
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    for payment in mover.payments(marking, cast):
        creatures = sum(s.transition.startswith("convoke:") for s in payment)
        lands = sum(s.transition.startswith("mana:me:Forest") for s in payment)
        assert creatures + lands == 5  # one mana of {3}{G}{G} each


def test_creatures_pay_only_the_convoke_spell() -> None:
    net, marking = _position()
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    assert mover.with_mana(marking, net.transitions["cast:me:Toll"]) is None  # three mana, two lands
    tapped = net.fire(marking, "convoke:me:Elf:G@bf")
    assert not net.enabled({**tapped, "mana:me": 2, "mana:me:G": 2}, net.transitions["cast:me:Toll"])
    # the credit is gone once the step ends
    passed = net.fire(tapped, "pass:me:main1")
    assert not passed.get("cvk:me:G")


SOW: dict[str, Any] = {  # create a 1/1 green Sprout creature token
    "name": "Sow", "typeLine": "Sorcery", "manaCost": "{1}", "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "createTokens", "controller": YOU, "quantity": {"kind": "integer", "value": 1}, "token": {
            "abilities": [], "colors": ["Green"], "power": {"kind": "integer", "value": 1}, "subtypes": ["Sprout"],
            "toughness": {"kind": "integer", "value": 1}, "types": ["Creature"]}}]}]}


def test_the_colours_of_a_card() -> None:
    assert card_colors({"manaCost": "{2}{B/G}"}) == {"B", "G"}  # both halves of a hybrid symbol
    assert card_colors({"manaCost": "{C}{X}{2/W}{U/P}"}) == {"W", "U"}
    own = {"kind": "colorSetModification", "colors": ["G"], "copiable": True}  # as the Engine shows a token
    assert card_colors({"manaCost": "", "rules": [own]}) == {"G"}
    assert card_colors({"manaCost": "", "isToken": True, "colors": ["Green"]}) == {"G"}


def test_green_tokens_alone_pay_the_green_pips() -> None:
    net = build_petri_net([GATHER] * 4 + [SOW] * 4, [ELF] * 4)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Gather": 1, "bf:me:Sprout": 5, "creatures:me": 5, "perms:me": 5})
    payment = Mover(net, "me", relevant=None, own_turn_moves=True).with_mana(marking, net.transitions["cast:me:Gather"])
    assert payment is not None
    taps = [s.transition.split("@")[0] for s in payment for _ in range(s.times)]
    assert sorted(taps) == ["convoke:me:Sprout"] * 3 + ["convoke:me:Sprout:G"] * 2
