from __future__ import annotations

from pathlib import Path

import pytest

from deepdeck_learner import card_models, deck_workshop
from deepdeck_learner.blank_cards import with_readable_faces

FRONT = {
    "name": "Delver of Secrets",
    "type_line": "Creature — Human Wizard",
    "mana_cost": "{U}",
    "oracle_text": "At the beginning of your upkeep, look at the top card of your library.",
    "colors": ["U"],
    "power": "1",
    "toughness": "1",
}
BACK = {
    "name": "Insectile Aberration",
    "type_line": "Creature — Human Insect",
    "mana_cost": "",
    "oracle_text": "Flying",
    "colors": ["U"],
    "power": "3",
    "toughness": "2",
}
PRINTED = {
    "id": "delver",
    "name": "Delver of Secrets // Insectile Aberration",
    "type_line": "Creature — Human Wizard // Creature — Human Insect",
    "layout": "transform",
    "cmc": 1.0,
    "color_identity": ["U"],
    "card_faces": [FRONT, BACK],
}


def test_a_two_faced_card_added_by_name_keeps_its_cost_and_its_faces() -> None:
    card = deck_workshop._resolved_card(PRINTED, quantity=3, section="main", tags=[])

    assert (card["manaCost"], card["colors"]) == ("{U}", ["U"])
    assert (card["power"], card["toughness"]) == ("1", "1")
    assert [face["manaCost"] for face in card["faces"]] == ["{U}", ""]
    assert card["faces"][1]["oracleText"] == "Flying"


def test_a_split_card_keeps_the_cost_of_both_halves() -> None:
    halves = [
        {"name": "Rough", "type_line": "Sorcery", "mana_cost": "{1}{R}", "oracle_text": "2 damage"},
        {"name": "Tumble", "type_line": "Sorcery", "mana_cost": "{5}{R}", "oracle_text": "6 damage"},
    ]
    printed = {
        "id": "rough",
        "name": "Rough // Tumble",
        "type_line": "Sorcery // Sorcery",
        "mana_cost": "{1}{R} // {5}{R}",
        "colors": ["R"],
        "layout": "split",
        "card_faces": halves,
    }

    card = deck_workshop._resolved_card(printed, quantity=1, section="sideboard", tags=[])

    assert card["manaCost"] == "{1}{R} // {5}{R}"
    assert [face["typeLine"] for face in card["faces"]] == ["Sorcery", "Sorcery"]


def test_a_deck_already_saved_with_scryfall_faces_is_playable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = {
        "id": "delver",
        "scryfallId": "delver",
        "name": PRINTED["name"],
        "typeLine": PRINTED["type_line"],
        "manaCost": "",
        "oracleText": "",
        "colors": [],
        "layout": "transform",
        "power": None,
        "toughness": None,
        "faces": [FRONT, BACK],
    }
    monkeypatch.setattr(card_models, "enrich_card_characteristics", lambda root, cards: cards)
    asked: list[dict] = []

    def compile_rules(root: Path, engine_url: str, cards: list[dict]) -> dict[str, list]:
        asked.extend(cards)
        return {"delver": [{"id": "rule"}]}

    monkeypatch.setattr(card_models, "compile_oracle_rules", compile_rules)

    [seated] = card_models.refresh_playtest_deck(tmp_path, "http://engine", "deck", [saved])

    assert (seated["manaCost"], seated["power"]) == ("{U}", "1")
    assert seated["faces"][0]["oracleText"] == FRONT["oracle_text"]
    assert asked[0]["faces"][1]["manaCost"] == ""
    assert seated["rules"] == [{"id": "rule"}]


def test_a_card_whose_faces_are_already_readable_is_left_alone() -> None:
    card = {"name": "A // B", "faces": [{"name": "A", "typeLine": "Instant"}]}

    assert with_readable_faces(card) is card
