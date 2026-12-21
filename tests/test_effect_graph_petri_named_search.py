""""Choose a card name; search target opponent's graveyard, hand and library for up to four
cards with that name and exile them": finding none, naming a card of theirs and exiling its
graveyard copies, or its copies known in their hand, which they draw a card for (an
approximation: their library and unknown hand are not searched), from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

AIMED = {"kind": "chosenTarget", "id": "targetPlayer"}
NAMED = {"kind": "chosenCardName", "decisionId": "cardName"}
EGO: dict[str, Any] = {"name": "Ego", "typeLine": "Sorcery", "manaCost": "{1}", "rules": [{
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
OX = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}
ELK = {**OX, "name": "Elk", "typeLine": "Creature — Elk"}


def _cast(move: str, graveyard: int) -> dict[str, float]:
    net = build_petri_net([EGO] * 10, [OX] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Ego": 1, "mana:me": 1, "mana:me:C": 1, "gy:opponent": graveyard,
                    "gy:opponent:Ox": graveyard, "hand:opponent": 3})
    return net.fire(marking, move)


def test_finding_none_exiles_and_draws_nothing() -> None:
    after = _cast("cast:me:Ego", 2)
    assert after.get("gy:me:Ego") == 1 and after.get("gy:opponent:Ox") == 2 and not after.get("exile:opponent")
    assert after.get("hand:opponent") == 3 and not after.get("drawReq:me") and not after.get("drawReq:opponent")


def test_naming_their_card_exiles_its_graveyard_copies() -> None:
    net = build_petri_net([EGO] * 10, [OX] * 10)
    named = net.transitions["cast:me:Ego#named:Ox"]
    assert named.provenance.get("approximate") and any(p == "approxNamedSearch" for p, _ in named.outputs)
    after = _cast("cast:me:Ego#named:Ox", 2)
    assert after.get("exile:opponent") == 2 and not after.get("gy:opponent:Ox") and not after.get("gy:opponent")
    assert not net.enabled({**_cast("cast:me:Ego", 0), "hand:me:Ego": 1, "hand:me": 1, "mana:me": 1, "mana:me:C": 1},
                           named)  # nothing of that name in their graveyard


def test_naming_a_card_known_in_their_hand_exiles_it_and_they_draw_for_each() -> None:
    net = build_petri_net([EGO] * 10, [OX] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Ego": 1, "mana:me": 1, "mana:me:C": 1,
                    "hand:opponent": 5, "hand:opponent:Ox": 4})
    after = net.fire(marking, "cast:me:Ego#named:Ox@hand")
    assert after.get("drawReq:opponent") == 4 and after.get("hand:opponent") == 1
    assert after.get("exile:opponent:Ox") == 4 and not after.get("hand:opponent:Ox")


def test_an_unseen_draw_of_theirs_fires_the_triggers_on_their_draws() -> None:
    drawn = {"kind": "cardDrawn", "player": {"kind": "opponent"}}
    watcher = {"name": "Watcher", "typeLine": "Enchantment", "manaCost": "{1}", "rules": [
        {"kind": "triggeredAbility", "source": {"kind": "self"}, "event": drawn, "effects": [
            {"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
             "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    net = build_petri_net([watcher] * 10, [OX] * 10)
    place = next(p for p in net.places if p.startswith("trig:me:Watcher"))
    assert any(p == place for p, _ in net.transitions["draw:opponent:Ox@unseen"].outputs)
