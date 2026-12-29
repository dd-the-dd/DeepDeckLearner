"""What the playable net does not do of a card is said: text the Engine did not compile, effects in no move."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net
from deepdeck_examples.effect_graph.petri_unread import (
    ANSWERS,
    answers,
    store_answers,
    unread_effects,
)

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


def test_a_generic_mana_cost_is_paid_by_the_move() -> None:
    relic = {"name": "Relic", "typeLine": "Artifact", "manaCost": "{1}", "rules": [
        {"kind": "activatedAbility", "costs": [{"kind": "payMana", "manaCost": "{3}"}], "effects": [DRAW]}]}
    assert unread_effects(relic) == []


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


def test_a_card_a_wish_takes_and_a_card_of_a_named_subtype_are_there() -> None:
    def take(where: dict[str, Any], zone: str) -> list[dict[str, Any]]:
        return [{"kind": "chooseCards", "id": "taken", "player": YOU, "minimum": {"kind": "integer", "value": 0},
                 "maximum": {"kind": "integer", "value": 1},
                 "candidates": {"kind": "cards", "where": where, "zone": {"kind": zone, "player": YOU}}},
                {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "taken"}, "to": {"kind": "hand", "player": YOU}}]

    assert unread_effects(spell(*take({"kind": "cardTypeContains", "value": "Sorcery"}, "outsideGame"))) == []
    assert unread_effects(spell(*take({"kind": "subtypeContains", "value": "Sphinx"}, "library"))) == []


def test_a_compiled_piece_in_no_move_is_said_by_the_net(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every piece of a card is in a move of its net or in a report on it: here one the net has no reader for."""
    lost = spell(DRAW, {"kind": "unattachPermanent", "permanent": SELF})
    field = {"name": "Field", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
    file = tmp_path / "answers.json"
    monkeypatch.setenv(ANSWERS, str(file))
    assert answers([lost, field])[1] == ["Field", "Lesson"]
    assert store_answers([lost], file) == 1 and store_answers([lost], file) == 0  # kept until its rules or the code change
    assert build_petri_net([lost, field] * 4, [field] * 12).unread == {"Lesson": ["unattachPermanent@rules[0].effects[1]"]}
    assert answers([spell(DRAW)]) == ({}, ["Lesson"])  # other rules: no answer yet


def test_a_part_the_graph_has_no_reading_for_is_said_by_the_net() -> None:
    odd = spell(DRAW, {"kind": "somethingNobodyReads"})
    field = {"name": "Field", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
    said = build_petri_net([odd, field] * 4, [field] * 12).unread["Lesson"]
    assert [part.split("@")[0] for part in said] == ["somethingNobodyReads"]
