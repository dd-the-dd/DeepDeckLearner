"""A wish: a card taken from the sideboard, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)
from deepdeck_examples.effect_graph.proof_search import AndOrSearch

ME = {"kind": "controllerOf", "object": {"kind": "self"}}
BLANK = {"name": "Blank", "typeLine": "Instant", "manaCost": "{9}", "rules": []}
CHOSEN = {"kind": "decisionResult", "decisionId": "taken"}
WISH = {"name": "Wish", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"}, "effects": [
        {"kind": "optionalEffects", "player": ME, "effects": [
            {"kind": "chooseCards", "id": "taken", "player": ME, "minimum": {"kind": "integer", "value": 1},
             "maximum": {"kind": "integer", "value": 1}, "candidates": {
                 "kind": "cards", "where": {"kind": "cardTypeContains", "value": "Sorcery"},
                 "zone": {"kind": "outsideGame", "player": ME}}},
            {"kind": "moveCards", "cards": CHOSEN, "to": {"kind": "hand", "player": ME}}]},
        {"kind": "moveCards", "cards": {"kind": "self"}, "to": {"kind": "exile", "player": {
            "kind": "ownerOf", "object": {"kind": "self"}}}}]}]}


def _drain(name: str, type_line: str = "Sorcery") -> dict[str, Any]:
    return {"name": name, "typeLine": type_line, "manaCost": "{B}", "isSideboard": True, "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"}, "effects": [{
            "kind": "loseLife", "amount": {"kind": "integer", "value": 5}, "player": {"kind": "opponentsOf", "player": ME}}]}]}


LIST = [WISH] * 4 + [_drain("Drain"), _drain("Drain"), _drain("Trick", "Instant")]


def _start(net: Any) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 1, "hand:me:Wish": 1, "mana:me": 2, "mana:me:B": 2, "startLife:opponent": 5})
    return marking


def test_a_wish_takes_a_card_of_the_sideboard_its_filter_accepts() -> None:
    net = build_petri_net(LIST, [BLANK] * 10)
    assert net.wished == {"side:me:Drain": 2.0} and not any("Trick" in t for t in net.transitions)
    after = net.fire(_start(net), "cast:me:Wish:Drain")
    assert after["hand:me:Drain"] == after["hand:me"] == after["side:me:Drain"] == 1
    assert after["exile:me"] == 1 and not after.get("gy:me") and not after.get("gy:me:Wish")
    assert "cast:me:Wish" in net.transitions  # it may take none


def test_the_wished_card_wins_the_game() -> None:
    net = build_petri_net(LIST, [BLANK] * 10)
    assert AndOrSearch(net, "me").prove(_start(net), max_seconds=10).status == "proven"
    gone = {**_start(net), "side:me:Drain": 0}
    assert AndOrSearch(net, "me").prove(gone, max_seconds=10).status != "proven"


def test_a_sideboard_no_card_reaches_stays_out_of_the_net() -> None:
    net = build_petri_net([BLANK] * 4 + LIST[4:], [BLANK] * 10)
    assert not net.wished and not any("Drain" in p for p in net.places)


def test_the_reader_counts_the_cards_left_in_my_sideboard() -> None:
    net = build_petri_net(LIST, [BLANK] * 10)
    players = [{"id": "a", "life": 20, "sideboard": [{"instanceId": "s1", "definition": _drain("Drain")}]}, {"id": "b", "life": 20}]
    seen = {"players": players, "activePlayer": 0, "step": "precombatMain", "turnNumber": 1}
    assert marking_from_decision(net, {"playerId": "a", "observation": seen})["side:me:Drain"] == 1
    del players[0]["sideboard"]
    assert marking_from_decision(net, {"playerId": "a", "observation": seen})["side:me:Drain"] == 2


def test_a_card_from_outside_the_game_or_from_exile() -> None:
    def choose(zone: str) -> dict[str, Any]:
        return {"effects": [{"kind": "chooseCards", "id": "taken", "player": ME, "minimum": {"kind": "integer", "value": 1},
                             "maximum": {"kind": "integer", "value": 1}, "candidates": {
                                 "kind": "cards", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                                 "zone": {"kind": zone, "player": ME}}}]}

    keeper = {"name": "Keeper", "typeLine": "Artifact", "manaCost": "{4}", "rules": [{
        "kind": "activatedAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}], "effects": [
            {"kind": "optionalEffects", "player": ME, "effects": [
                {"kind": "chooseOneEffect", "player": ME, "options": [choose("outsideGame"), choose("exile")]},
                {"kind": "moveCards", "cards": CHOSEN, "to": {"kind": "hand", "player": ME}}]}]}]}
    relic = {"name": "Relic", "typeLine": "Artifact", "manaCost": "{1}", "rules": [], "isSideboard": True}
    net = build_petri_net([keeper] * 4 + [relic], [BLANK] * 10)
    marking = {**initial_marking(net, active="me", step="main1"), "bf:me:Keeper": 1, "perms:me": 1, "artifacts:me": 1}
    after = net.fire(marking, "act:me:Keeper:0:Relic")
    assert after["hand:me:Relic"] == 1 and not after.get("side:me:Relic")
