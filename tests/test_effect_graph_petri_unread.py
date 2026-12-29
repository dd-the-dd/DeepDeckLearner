"""What the playable net does not do of a card is said: text the Engine did not compile, effects in no move."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.petri_unread import unread_effects

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
DRAW = {"kind": "drawCards", "player": YOU, "count": {"kind": "integer", "value": 2}}
RED = {"kind": "colorContains", "value": "Red"}


def spell(*effects: dict[str, Any], decisions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    declaration = {"declaration": {"kind": "castingDeclaration", "decisions": decisions}} if decisions else {}
    return {"name": "Lesson", "typeLine": "Sorcery", "manaCost": "{1}{U}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": list(effects), **declaration}]}


def test_an_effect_in_no_move_is_named_and_the_others_are_not() -> None:
    lost = {"kind": "unattachPermanent", "permanent": SELF}  # nothing in the net reads it
    assert unread_effects(spell(DRAW)) == []
    assert unread_effects(spell(DRAW, lost)) == [{"kind": "unattachPermanent", "path": "rules[0].effects[1]"}]


def test_an_effect_with_a_narrow_target_finds_one_on_the_board() -> None:
    aim = {"kind": "chooseTargets", "id": "aim", "minimum": 1, "maximum": 1, "candidates": {"kind": "permanents", "where": RED}}
    destroy = {"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "aim"}}
    assert unread_effects(spell(destroy, decisions=[aim])) == []


def test_the_net_names_the_cards_whose_text_is_not_all_compiled() -> None:
    whole = {**spell(DRAW), "oracleText": "Draw two cards."}
    part = {**whole, "name": "Half Lesson", "oracleText": "Draw two cards.\nThen something nobody compiled."}
    field = {"name": "Field", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
    net = build_petri_net([whole, part, field] * 4, [field] * 12)
    assert net.unread == {"Half Lesson": ["text"]} and net.to_dict()["unread"] == net.unread
