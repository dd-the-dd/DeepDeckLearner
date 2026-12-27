"""A spell that exiles every copy of a card in a graveyard (Surgical Extraction's shape, hand-built IR): it used to
be read as cards of no name leaving every zone of both players, for free, and as a search for a good card."""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Decision, Game

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.net_adversary import _same_extracted, _same_payment
from deepdeck_examples.strategic_graph import _base_card_tags

SELF = {"kind": "self"}
MINE = {"kind": "controllerOf", "object": SELF}
TARGET = {"kind": "chosenTarget", "id": "card"}
OWNER = {"kind": "ownerOf", "object": TARGET}
NOT_LAND = {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}
FOUND = {"kind": "decisionResult", "decisionId": "found"}
EXTRACT: dict[str, Any] = {"name": "Extract", "typeLine": "Instant", "manaCost": "{B/P}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "card", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "cards", "zone": {"kind": "anyGraveyard"}, "where": NOT_LAND}}]},
    "effects": [
        {"kind": "chooseCards", "id": "found", "minimum": 0, "player": MINE, "from": {"kind": "union", "sets": [
            {"kind": "cardsInZone", "zone": {"kind": zone, "player": OWNER},
             "where": {"kind": "sharesCharacteristic", "characteristic": "name", "object": TARGET}}
            for zone in ("graveyard", "hand", "library")]}},
        {"kind": "moveCards", "cards": FOUND, "to": {"kind": "exile", "player": OWNER}},
        {"kind": "recordLibrarySearch", "cards": FOUND, "player": MINE},
        {"kind": "shuffleZone", "performer": OWNER, "zone": {"kind": "library", "player": OWNER}}]}]}
TUTOR = {"name": "Tutor", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
    "kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "chooseCards", "id": "found", "minimum": 0, "maximum": 1, "player": MINE,
         "from": {"kind": "cardsInZone", "zone": {"kind": "library", "player": MINE}}},
        {"kind": "moveCards", "cards": FOUND, "to": {"kind": "hand", "player": MINE}},
        {"kind": "recordLibrarySearch", "cards": FOUND, "player": MINE}]}]}
OX = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}
BOG = {"name": "Bog", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
LIFE = "cast:me:Extract#extracts"
MANA = "cast:me:Extract@mana#extracts"


def _position() -> tuple[Any, dict[str, float]]:
    net = build_petri_net([EXTRACT] * 4 + [OX] * 4 + [BOG] * 12, [OX] * 8 + [BOG] * 12)
    marking = dict(initial_marking(net, active="me", step="main1"))
    marking.update({"hand:me": 3, "hand:me:Extract": 2, "hand:me:Ox": 1, "hand:opponent": 5,
                    "lib:me": 10, "lib:me:Extract": 1, "lib:me:Ox": 2, "lib:me:Bog": 7})
    for side in ("me", "opponent"):
        marking.update({f"gy:{side}": 2, f"gy:{side}:Ox": 1, f"gy:{side}:Bog": 1})
    return net, marking


def test_it_exiles_every_copy_of_the_card_from_its_owner_only() -> None:
    net, marking = _position()
    after = net.fire(marking, f"{LIFE}:me:Ox")
    assert after["exile:me:Ox"] == 4 and not any(after.get(f"{zone}:me:Ox") for zone in ("gy", "hand", "lib"))
    assert after["hand:me"] == 1 and after["lib:me"] == 8
    assert after["hand:opponent"] == 5 and after["gy:opponent:Ox"] == 1 and not after.get("exile:opponent")
    theirs = net.fire(marking, f"{LIFE}:opponent:Ox")
    assert theirs["exile:opponent"] == 1 and theirs["hand:me:Ox"] == 1 and theirs["lib:me:Ox"] == 2


def test_it_needs_a_target_it_may_choose() -> None:
    net, marking = _position()
    assert "cast:me:Extract" not in net.transitions and f"{LIFE}:me:Bog" not in net.transitions
    assert not net.enabled({**marking, "gy:me": 1, "gy:me:Ox": 0}, net.transitions[f"{LIFE}:me:Ox"])


def test_the_copy_being_cast_is_not_exiled() -> None:
    net, marking = _position()
    after = net.fire({**marking, "gy:me": 3, "gy:me:Extract": 1}, f"{LIFE}:me:Extract")
    # one in the graveyard, the other one in hand, one in the library; the one cast goes to the graveyard
    assert after["exile:me:Extract"] == 3 and after["gy:me:Extract"] == 1 and after["hand:me"] == 1


def test_phyrexian_mana_is_paid_with_two_life_or_with_its_mana() -> None:
    net, marking = _position()
    assert net.fire(marking, f"{LIFE}:me:Ox").get("lifeLost:me", 0) == marking.get("lifeLost:me", 0) + 2
    assert not net.enabled(marking, net.transitions[f"{MANA}:me:Ox"])
    paid = net.fire({**marking, "mana:me": 1, "mana:me:B": 1}, f"{MANA}:me:Ox")
    assert not paid.get("mana:me") and paid.get("lifeLost:me", 0) == marking.get("lifeLost:me", 0)


def test_the_engine_s_action_is_told_by_its_target_and_its_payment() -> None:
    net, _ = _position()
    state = {"players": [{"id": side, "graveyard": [{"instanceId": f"{side}-ox", "name": "Ox", "definition": OX}]}
                         for side in ("seat-1", "seat-2")]}

    def action(side: str, life: int) -> dict[str, Any]:
        return {"id": f"{side}{life}", "kind": "castSpell", "decisions": {
            "card": [{"card": {"instanceId": f"{side}-ox"}}],
            "manaPayment": [{"kind": "phyrexianManaPayment", "lifePaid": life}]}}

    raw = {"id": "d", "kind": "priority", "playerId": "seat-1", "options": [action("seat-1", 2), action("seat-2", 0)]}
    decision = Decision("r", "seat-1", raw, Game(state, "seat-1"))
    mine, theirs = decision.actions
    own, foe, mana = (net.transitions[i] for i in (f"{LIFE}:me:Ox", f"{LIFE}:opponent:Ox", f"{MANA}:me:Ox"))
    assert _same_extracted(own, decision, mine) and not _same_extracted(own, decision, theirs)
    assert _same_extracted(foe, decision, theirs) and not _same_extracted(foe, decision, mine)
    assert _same_payment(own, mine) and not _same_payment(own, theirs) and _same_payment(mana, theirs)


def test_a_search_that_only_exiles_is_no_tutor() -> None:
    assert "tutor" in _base_card_tags(TUTOR)
    assert not _base_card_tags(EXTRACT) & {"tutor", "card_selection", "cantrip"}
