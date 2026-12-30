from __future__ import annotations

from pathlib import Path

import pytest

from deepdeck_learner import blank_cards, card_models, catalogs, deck_legality, deck_workshop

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
                {
                    "name": "Insectile Aberration",
                    "type_line": "Creature — Human Insect",
                    "power": "3",
                    "toughness": "2",
                },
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


def _bare_commander_deck(root: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A deck the site sent by names and pictures only, whose cards were looked up once."""
    printed = [
        {
            "name": "Toph, the First Metalbender",
            "type_line": "Legendary Creature",
            "mana_cost": "{1}{R}{G}{W}",
            "colors": ["G", "R", "W"],
            "color_identity": ["G", "R", "W"],
        }
    ]
    monkeypatch.setattr(blank_cards.scryfall, "post_collection", _scryfall(printed, []))
    card = {"name": printed[0]["name"], "section": "commander", "colorIdentity": []}
    deck = {
        "schemaVersion": deck_workshop.SCHEMA_VERSION,
        "id": "localdeck-000000000001",
        "name": "Toph",
        "format": "commander",
        "cards": [{**card, "typeLine": "", "manaCost": "", "quantity": 1, "tags": []}],
    }
    blank_cards.complete_blank_cards(root, deck["cards"])
    return deck_workshop.store_workspace(root, deck)


def test_a_deck_of_bare_cards_shows_its_colors_and_is_saved_as_it_came(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deck = _bare_commander_deck(tmp_path, monkeypatch)
    [listed] = deck_workshop.list_decks(tmp_path)
    assert listed["colors"] == ["W", "R", "G"]
    [offered] = catalogs.downloaded_decks(tmp_path, "commander")
    assert offered["colors"] == ["W", "R", "G"]
    [shown] = deck_workshop.shown_deck(tmp_path, deck["id"])["cards"]
    assert (shown["manaCost"], shown["name"]) == ("{1}{R}{G}{W}", "Toph, the First Metalbender")
    [saved] = deck_workshop.find_deck(tmp_path, deck["id"])["cards"]
    assert (saved["manaCost"], saved["colorIdentity"]) == ("", [])


def test_a_bare_commander_does_not_cut_the_cards_of_its_colors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deck = _bare_commander_deck(tmp_path, monkeypatch)
    monkeypatch.setattr(deck_legality, "card_legalities", lambda *_, **__: {})
    cards = [
        *deck["cards"],
        {"name": "Lightning Bolt", "typeLine": "Instant", "colorIdentity": ["R"], "quantity": 1},
        {"name": "Counterspell", "typeLine": "Instant", "colorIdentity": ["U"], "quantity": 1},
    ]
    report = deck_legality.enforce(tmp_path, cards, "commander")[1]
    cut = [item["name"] for item in report["changes"] if item["reason"] == "color_identity"]
    assert cut == ["Counterspell"]
