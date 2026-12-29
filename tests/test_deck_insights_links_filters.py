"""What a link says of the cards it moves: whose they are, which ones, how much together (Rule IR written as the Engine does)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.deck_insights.card_links import card_links, object_matches, unread_parts

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
LAND = {"kind": "cardTypeContains", "value": "Land"}


def card(rules: list[dict[str, Any]], line: str = "Sorcery", cost: str = "{B}") -> dict[str, Any]:
    return {"name": "Card", "typeLine": line, "manaCost": cost, "oracleText": "", "rules": rules}


def spell(*effects: dict[str, Any], decisions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    declaration = {"declaration": {"kind": "castingDeclaration", "decisions": decisions}} if decisions else {}
    return {"kind": "spellAbility", "source": SELF, "effects": list(effects), **declaration}


def put(zone: str, **choice: Any) -> list[dict[str, Any]]:
    """Choose creature cards in a zone and put them onto the battlefield."""
    return [{"kind": "chooseCards", "id": "chosen", "player": YOU, **choice,
             "from": {"kind": "cardsInZone", "where": CREATURE, "zone": {"kind": zone, "player": YOU}}},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "chosen"},
             "to": {"kind": "battlefield", "player": YOU}}]


def links(rows: list[dict[str, Any]], how: str) -> set[tuple[str, str, str | None]]:
    return {(r["hub"], r["direction"], r["other"]) for r in rows if r["how"] == how}


def test_each_player_moves_their_own_cards() -> None:
    performer = {"kind": "boundValue", "id": "who"}
    inside = put("graveyard")
    whole = {"kind": "optionalEffects", "performer": performer, "player": YOU, "effects": inside}
    for effects in ([whole], [{**e, "performer": performer} for e in inside]):  # said once, or on each effect
        rows = card_links(card([spell({"kind": "forEachPlayer", "bind": "who", "players": {"kind": "eachPlayer"}, "effects": effects})]))
        assert links(rows, "moveCards") == {
            ("me:graveyard", "consumes", "me:battlefield"), ("me:battlefield", "produces", "me:graveyard"),
            ("opponent:graveyard", "consumes", "opponent:battlefield"), ("opponent:battlefield", "produces", "opponent:graveyard")}
        assert all(r["filter"] == CREATURE for r in rows if r["how"] == "moveCards")


def test_a_counterspell_says_what_it_may_counter() -> None:
    noncreature = {"kind": "not", "operand": CREATURE}
    target = {"kind": "chooseTargets", "id": "aim", "minimum": 1, "maximum": 1, "candidates": {"kind": "spells", "where": noncreature}}
    for effect in ({"kind": "counterSpell", "spell": {"kind": "chosenTarget", "id": "aim"}},
                   {"kind": "counterStackObject", "object": {"kind": "chosenTarget", "id": "aim"}}):
        row = next(r for r in card_links(card([spell(effect, decisions=[target])], "Instant", "{U}")) if r["hub"] == "opponent:stack")
        assert row["direction"] == "answers" and row["filter"] == noncreature


def test_a_total_mana_value_bounds_each_card_and_is_kept() -> None:
    limit = [{"kind": "totalAtMost", "property": "manaValue", "value": {"kind": "integer", "value": 4}}]
    rows = [r for r in card_links(card([spell(*put("graveyard", setConstraints=limit))])) if r["how"] == "moveCards"]
    assert rows and all(r["total"] == limit for r in rows)
    small, big = ({"typeLine": "Creature", "manaValue": n, "keywords": []} for n in (4, 5))
    assert all(object_matches(small, r["filter"]) and object_matches(big, r["filter"]) is False for r in rows)
    assert all(r["total"] is None for r in card_links(card([spell(*put("graveyard"))])))


def test_a_total_on_targets_is_read_too() -> None:
    limit = {"kind": "totalAtMost", "property": "manaValue", "value": {"kind": "integer", "value": 3}}
    aim = {"kind": "chooseTargets", "id": "aim", "minimum": 0, "maximum": 3, "selectionConstraint": limit,
           "candidates": {"kind": "cards", "where": CREATURE, "zone": {"kind": "graveyard", "player": YOU}}}
    back = {"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "aim"}, "to": {"kind": "battlefield", "player": YOU}}
    rows = [r for r in card_links(card([spell(back, decisions=[aim])])) if r["how"] == "moveCards"]
    assert rows and all(r["total"] == [limit] for r in rows)


def test_a_card_with_no_mana_cost_is_not_cast_from_the_hand() -> None:
    draw = spell({"kind": "drawCards", "player": YOU, "count": {"kind": "integer", "value": 2}})
    for cost, casts in (("", 0), ("{0}", 1), ("{1}{B}", 1)):
        assert sum(r["how"] == "cast" for r in card_links(card([draw], cost=cost))) == casts


def test_a_land_type_gives_its_mana_whatever_else_the_land_says() -> None:
    tapped = {"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
              "replacement": [{"kind": "setEnteringState", "object": SELF, "tapped": True}]}
    for rules in ([], [tapped]):
        mana = [r["mana"] for r in card_links(card(rules, "Land — Swamp Forest", "")) if r["hub"] == "me:mana"]
        assert mana == ["BG"]
    assert not [r for r in card_links(card([tapped], "Land", "")) if r["hub"] == "me:mana"]


def test_giving_lands_a_type_gives_them_its_mana() -> None:
    every = card([{"kind": "staticAbility", "source": SELF, "modifiers": [
        {"kind": "addSubtype", "subtype": "Swamp", "objects": {"kind": "permanents", "where": LAND}}]}], "Legendary Land", "")
    made = [r for r in card_links(every) if r["hub"] == "me:mana"]
    assert [(r["mana"], r["filter"]) for r in made] == [("B", LAND)] and unread_parts(every) == []
