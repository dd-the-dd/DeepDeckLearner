"""Lines of several cheap cards on one turn, in the net and among a deck's lines, from hand-built Engine IR."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

from deepdeck_examples.effect_graph.deck_lines import DeckLine, DeckLines, Seen
from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_marking import marking_from_decision
from deepdeck_examples.effect_graph.resources import Resources

ME = {"kind": "controllerOf", "object": {"kind": "self"}}
FOE = {"kind": "opponentsOf", "player": ME}
SELF = {"kind": "self"}
LAND = {"kind": "cardTypeContains", "value": "Land"}
LIBRARY = {"kind": "library", "player": ME}


def _number(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _card(name: str, kind: str, cost: str = "", *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": kind, "manaCost": cost, "rules": [{"source": SELF, **r} for r in rules]}


def _spell(*effects: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"kind": "spellAbility", "effects": list(effects), **more}


def _land(name: str, mana: str) -> dict[str, Any]:
    return _card(name, "Land", "", {"kind": "manaAbility", "costs": [{"kind": "tap", "object": SELF}],
                                    "effects": [{"kind": "addMana", "mana": mana, "player": ME}]})


FOUND = {"decisionId": "found", "kind": "decisionResult"}
PERFORMER = {"id": "each", "kind": "boundValue"}
TARGET = {"declaration": {"kind": "castingDeclaration", "decisions": [
    {"id": "foe", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
     "candidates": {"kind": "players", "where": {"kind": "isOpponentOf", "player": ME}}}]}}
TRAP = _card("Trap", "Instant — Trap", "{3}{U}{U}", {"kind": "keywordAbility", "ability": {
    "kind": "alternativeCost", "costs": [{"kind": "payMana", "manaCost": "{0}"}],
    "condition": {"kind": "compare", "operator": ">=", "right": _number(1), "left": {
        "kind": "countEventsThisTurn", "event": "librarySearched", "player": FOE, "where": None}}}},
    _spell({"kind": "mill", "count": _number(13), "player": {"id": "foe", "kind": "chosenTarget"}}, **TARGET))
SYMMETRY = _card("Symmetry", "Sorcery", "{B}", _spell(
    {"kind": "forEachPlayer", "bind": "each", "players": {"id": "both", "kind": "chosenTargets"}, "effects": [
        {"kind": "chooseCards", "id": "found", "minimum": 1, "maximum": 1, "performer": PERFORMER, "player": ME,
         "candidates": {"kind": "cards", "where": None, "zone": LIBRARY}},
        {"kind": "shuffleZone", "zone": LIBRARY, "excludeCards": FOUND, "performer": PERFORMER},
        {"kind": "moveCards", "cards": FOUND, "performer": PERFORMER, "to": {**LIBRARY, "position": "top"}},
        {"kind": "recordLibrarySearch", "cards": FOUND, "performer": PERFORMER, "player": ME}]},
    declaration={"kind": "castingDeclaration", "decisions": [
        {"id": "both", "kind": "chooseTargets", "minimum": 2, "maximum": 2, "candidates": {"kind": "players"}}]}))
CANTRIP = _card("Cantrip", "Instant", "{U}", _spell({"kind": "drawCards", "count": _number(1), "player": ME}))
HAND = {"binding": "hand", "kind": "boundObjects"}
MANABOND = _card("Bond", "Enchantment", "{G}", {
    "kind": "triggeredAbility", "event": {"kind": "stepBegan", "step": "endStep", "player": ME}, "effects": [{
        "kind": "optionalAction", "player": ME, "onPerformed": [{"kind": "discardHand", "player": ME}], "actions": [
            {"kind": "bind", "id": "hand", "value": {"kind": "cardsInZone", "zone": {"kind": "hand", "player": ME}}},
            {"kind": "revealCards", "cards": HAND},
            {"kind": "moveCards", "cards": {"kind": "filterObjects", "objects": HAND, "where": LAND},
             "to": {"kind": "battlefield", "player": ME, "tapped": False}}]}]})
HUNT = _card("Hunt", "Sorcery", "{1}{U}", _spell(
    {"kind": "revealFromTopUntilCount", "bind": "seen", "count": _number(1), "zone": LIBRARY,
     "where": {"kind": "not", "operand": LAND}},
    {"kind": "moveCards", "cards": {"binding": "seen", "kind": "boundObjects"}, "to": {"kind": "hand", "player": ME}}))
FIELD = _card("Field", "Land", "", {
    "kind": "triggeredAbility", "condition": {"kind": "compare", "operator": ">=", "right": _number(3), "left": {
        "kind": "countDistinctPermanentNames", "player": ME, "where": LAND}},
    "event": {"kind": "oneOf", "events": [
        {"kind": "enterBattlefield", "object": SELF},
        {"kind": "permanentEntered", "excludeSource": True, "player": ME, "where": LAND}]},
    "effects": [{"kind": "createTokens", "controller": ME, "quantity": _number(1), "token": {
        "abilities": [], "colors": ["Black"], "power": _number(2), "toughness": _number(2),
        "subtypes": ["Zombie"], "types": ["Creature"]}}]})
KEEPER = _card("Keeper", "Creature — Elemental", "{2}{G}", {
    "kind": "staticAbility", "modifiers": [{"kind": "retainUnspentMana", "player": ME, "symbols": ["G"]}]})
WALKER = _card("Walker", "Artifact", "{6}")
SWAMP, ISLAND, FOREST = _land("Swamp", "{B}"), _land("Island", "{U}"), _land("Forest", "{G}")

MILL = build_petri_net([TRAP, SYMMETRY, CANTRIP, SWAMP], [ISLAND])
LANDS = build_petri_net([MANABOND, HUNT, FIELD, SWAMP, ISLAND, FOREST], [ISLAND])
MANA = build_petri_net([KEEPER, WALKER, FOREST], [ISLAND])


def _at(net: PetriNet, step: str = "main1", **places: float) -> dict[str, float]:
    marking = {p: n for p, n in initial_marking(net, active="me", step=step).items()
               if not p.startswith(("hand:", "lib:me:"))}
    marking.update({p.replace("__", ":"): n for p, n in places.items()})
    return marking


def _can(net: PetriNet, marking: dict[str, float], name: str) -> bool:
    return net.enabled(marking, net.transitions[name])


def test_a_library_searched_this_turn_makes_the_spell_free() -> None:
    before = _at(MILL, hand__me=2, hand__me__Trap=1, hand__me__Symmetry=1, lib__me__Trap=3, mana__me=1, mana__me__B=1)
    assert not _can(MILL, before, "cast:me:Trap@alt0")
    after = MILL.fire(before, "cast:me:Symmetry:Trap")
    assert _can(MILL, after, "cast:me:Trap@alt0")
    assert MILL.fire(after, "cast:me:Trap@alt0")["libOut:opponent"] == 13


def test_a_card_searched_to_the_top_is_the_next_one_drawn() -> None:
    before = _at(MILL, hand__me=1, hand__me__Symmetry=1, lib__me__Trap=3, lib__me__Swamp=50, mana__me=1, mana__me__B=1)
    after = MILL.fire(before, "cast:me:Symmetry:Trap")
    assert after["lib:me"] == before["lib:me"] and after.get("libOut:me", 0) == before.get("libOut:me", 0)
    drawn = {**after, "drawReq:me": 1}
    assert [t.id for t in MILL.transitions.values() if t.kind == "draw" and MILL.enabled(drawn, t)] == ["draw:me:Trap@top"]


def test_a_dig_goes_on_until_the_card_that_stops_it() -> None:
    marking = _at(LANDS, hand__me=1, hand__me__Hunt=1, mana__me=2, mana__me__U=2, lib__me__Forest=5, lib__me__Bond=1)
    marking = LANDS.fire(marking, "cast:me:Hunt")
    for _ in range(3):
        marking = LANDS.fire(marking, "draw:me:Forest")
        assert marking["drawReq:me"] == 1
    marking = LANDS.fire(marking, "draw:me:Bond")
    assert not marking.get("drawReq:me") and marking["hand:me:Forest"] == 3 and marking["hand:me:Bond"] == 1


def test_an_empty_library_ends_the_dig_without_a_loss() -> None:
    marking = _at(LANDS, **{"hunt__me__Hunt": 1, "drawReq__me": 1, "libOut__me": 53, "libSize__me": 53, "lib__me": 0})
    marking = LANDS.settle(marking)
    assert not marking.get("Lost:me") and not marking.get("drawReq:me")


@pytest.mark.parametrize(("lands", "zombies"), [(["Field", "Swamp", "Island"], 3), (["Field", "Swamp"], 0)])
def test_every_land_of_the_hand_enters_at_once_and_the_rest_is_discarded(lands: list[str], zombies: int) -> None:
    hand = {f"hand__me__{name}": 1 for name in lands}
    marking = _at(LANDS, "end", bf__me__Bond=1, hand__me=len(lands) + 1, hand__me__Hunt=1, **hand, **{"trig__me__Bond__0": 1})
    after = LANDS.fire(marking, "trigger:me:Bond:0")
    assert after["lands:me"] == len(lands) and not after.get("hand:me") and after["gy:me:Hunt"] == 1
    met = LANDS.transitions["trigger:me:Field:0"]
    count = 0
    while LANDS.enabled(after, met):
        after, count = LANDS.fire(after, met), count + 1
    assert count == zombies


def test_mana_stays_while_a_permanent_says_so() -> None:
    floating = {"mana__me": 3, "mana__me__G": 2, "mana__me__C": 1}
    step = "pass:me:main1"
    lost = MANA.fire(_at(MANA, **floating), step)
    assert not lost.get("mana:me") and not lost.get("mana:me:G")
    kept = MANA.fire(_at(MANA, keep__me__G=1, **floating), step)
    assert kept["mana:me"] == 2 and kept["mana:me:G"] == 2 and not kept.get("mana:me:C")


def test_mana_that_stays_adds_up_to_a_card_no_single_turn_pays_for() -> None:
    held = {"bf__me__Forest": 2, "lands__me": 2, "hand__me": 1, "hand__me__Walker": 1, "landDrops__me": 0}
    resources = Resources(MANA)
    assert resources.cards(_at(MANA, keep__me__G=1, **held), "me") > resources.cards(_at(MANA, **held), "me") + 0.1


def _lines(deck: list[dict[str, Any]], family: str) -> tuple[DeckLines, list[DeckLine]]:
    lines = DeckLines.of_deck(deck)
    return lines, [line for line in lines.lines if line.family == family]


def test_the_copies_one_search_frees_are_one_line_weighed_by_its_odds() -> None:
    deck = [TRAP] * 4 + [SYMMETRY] * 4 + [CANTRIP] * 8 + [SWAMP] * 22 + [ISLAND] * 22
    lines, freed = _lines(deck, "freedCopies")
    hand = Counter({"Symmetry": 1, "Trap": 2, "Cantrip": 1, "Swamp": 2, "Island": 1})
    library = Counter(str(c["name"]) for c in deck) - hand
    odds = {round(line.impact / freed[0].impact): max(
        lines.assembled(other, Seen({}, hand, {}, library, 53))[2] for other in freed if other.impact == line.impact)
        for line in freed}
    assert odds[2] == 1.0 and odds[3] == 1.0  # two in hand, a third found by the Symmetry and drawn
    assert odds[4] < 0.2
    assert not any(line.family == "alternativeCost" for line in lines.lines)


def test_a_hand_of_lands_put_into_play_is_a_line_of_two_cards() -> None:
    deck = [MANABOND] * 4 + [HUNT] * 4 + [FIELD] * 4 + [SWAMP] * 16 + [ISLAND] * 16 + [FOREST] * 16
    lines, bursts = _lines(deck, "landBurst")
    assert len(bursts) == 1 and 0.2 < bursts[0].impact <= 1.0
    library = Counter(str(c["name"]) for c in deck)
    hand = Counter({"Bond": 1, "Hunt": 1, "Island": 1, "Forest": 1})
    with_both = lines.assembled(bursts[0], Seen({}, hand, {}, library - hand, 56))
    assert with_both[2] == 1.0 > lines.assembled(bursts[0], Seen({}, {}, {}, library, 60, 7))[2] > 0


def test_the_names_of_the_lands_already_in_play_are_counted_at_a_real_position() -> None:
    lands = [{"instanceId": f"l{i}", "controller": "A", "owner": "A", "tapped": i == 0, "definition": land}
             for i, land in enumerate((SWAMP, SWAMP, ISLAND, FIELD))]
    seat = {"life": 20, "libraryCount": 40, "hand": [], "graveyard": []}
    observation = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {**seat, "id": "A", "battlefield": lands}, {**seat, "id": "B", "battlefield": []}]}
    assert marking_from_decision(LANDS, {"playerId": "A", "observation": observation})["landNames:me"] == 3
