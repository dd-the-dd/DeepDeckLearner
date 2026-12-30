from __future__ import annotations

from pathlib import Path

import pytest

from deepdeck_learner import blank_cards, card_models

BLANK = {"id": "workspace-card-0", "scryfallId": "workspace-card-0", "typeLine": "", "manaCost": ""}


def _scryfall(cards: list[dict], asked: list[list[dict]]):
    def post(identifiers: list[dict], **_: object) -> dict:
        asked.append(identifiers)
        return {"data": cards}

    return post


def test_a_card_saved_without_its_type_gets_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[list[dict]] = []
    printed = [
        {"name": "Brainstorm", "type_line": "Instant", "mana_cost": "{U}", "oracle_text": "Draw"},
        {
            "name": "Delver of Secrets // Insectile Aberration",
            "type_line": "Creature — Human Wizard // Creature — Human Insect",
            "layout": "transform",
            "card_faces": [
                {
                    "name": "Delver of Secrets",
                    "type_line": "Creature — Human Wizard",
                    "mana_cost": "{U}",
                    "power": "1",
                    "toughness": "1",
                },
                {"name": "Insectile Aberration", "type_line": "Creature — Human Insect"},
            ],
        },
    ]
    monkeypatch.setattr(blank_cards.scryfall, "post_collection", _scryfall(printed, asked))
    deck = [
        {**BLANK, "name": "Brainstorm", "quantity": 4},
        {**BLANK, "name": "Delver of Secrets"},
        {"name": "Island", "typeLine": "Basic Land — Island", "quantity": 10},
    ]
    brainstorm, delver, island = card_models.enrich_card_characteristics(tmp_path, deck)
    assert (brainstorm["typeLine"], brainstorm["manaCost"]) == ("Instant", "{U}")
    assert brainstorm["quantity"] == 4 and brainstorm["id"] == BLANK["id"]
    assert (delver["manaCost"], delver["power"], len(delver["faces"])) == ("{U}", "1", 2)
    assert island == deck[2]
    # Remembered: the next match asks nothing.
    card_models.enrich_card_characteristics(tmp_path, deck)
    assert len(asked) == 1


def test_a_deck_with_unknown_cards_does_not_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(blank_cards.scryfall, "post_collection", _scryfall([], []))
    with pytest.raises(card_models.CardModelError, match="Brainstorm"):
        card_models.enrich_card_characteristics(tmp_path, [{**BLANK, "name": "Brainstorm"}])


def test_the_table_receives_what_was_looked_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    printed = [{"name": "Archive Trap", "type_line": "Instant — Trap", "mana_cost": "{3}{U}{U}"}]
    monkeypatch.setattr(blank_cards.scryfall, "post_collection", _scryfall(printed, []))
    monkeypatch.setattr(
        card_models, "compile_oracle_rules", lambda root, url, cards: {BLANK["id"]: [{"kind": "x"}]}
    )
    entry = {**BLANK, "name": "Archive Trap", "quantity": 4, "section": "main"}
    [seated] = card_models.refresh_playtest_deck(tmp_path, "http://engine", "deck", [entry])
    assert (seated["typeLine"], seated["manaCost"]) == ("Instant — Trap", "{3}{U}{U}")
    assert (seated["quantity"], seated["section"], seated["id"]) == (4, "main", BLANK["id"])
    assert seated["rules"] == [{"kind": "x"}]


def test_a_token_saved_among_the_cards_stays_out_of_the_deck(tmp_path: Path) -> None:
    token = {"name": "Treasure", "typeLine": "Token Artifact — Treasure", "isToken": True}
    entry = {**BLANK, "name": "Treasure", "selectedOption": {"relatedTokens": [token]}}
    [treasure] = card_models.enrich_card_characteristics(tmp_path, [entry])
    assert treasure["isToken"] and treasure["isGamePiece"]
    assert treasure["typeLine"] == "Token Artifact — Treasure"
