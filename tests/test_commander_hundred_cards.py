"""A Commander match plays exactly 100 cards: the extra ones are cut with a warning."""

import pytest

from deepdeck_examples.local_batch import _legal_decks
from deepdeck_learner import blank_cards, deck_legality

HELPER = {"name": "Quest Reminder", "typeLine": "Card", "layout": "token"}


def _copy(name, type_line="Creature", **fields):
    return {
        "name": name,
        "typeLine": type_line,
        "isToken": False,
        "isGamePiece": False,
        "sourceSessionId": "deck",
        **fields,
    }


def _deck(spells):
    return [_copy(f"Spell {index}") for index in range(spells)]


LEADER = _copy("Leader", "Legendary Creature", isCommander=True)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(deck_legality, "card_legalities", lambda *_args, **_options: {})


def test_the_helper_card_is_cut_first_then_the_last_cards_never_the_commander(tmp_path, capsys):
    cards = [_copy(HELPER["name"], "Card"), *_deck(100), LEADER]

    [deck] = _legal_decks(tmp_path, [{"id": "d", "name": "Quests", "cards": cards}], "commander")

    names = [card["name"] for card in deck["cards"]]
    assert len(names) == 100
    assert "Leader" in names and "Quest Reminder" not in names and "Spell 99" not in names
    assert len(cards) == 102  # The saved list is left as it is.
    assert capsys.readouterr().out.strip() == (
        "Adjusted Quests for this match: "
        "1x Quest Reminder (over 100 cards); 1x Spell 99 (over 100 cards)"
    )


def test_a_deck_under_100_cards_is_refused_by_name_even_with_a_helper_card(tmp_path):
    cards = [LEADER, *_deck(98), _copy(HELPER["name"], "Card")]

    with pytest.raises(ValueError, match="Quests cannot be played.*this deck has 99"):
        _legal_decks(tmp_path, [{"id": "d", "name": "Quests", "cards": cards}], "commander")


def test_a_helper_card_saved_without_its_type_is_flagged_once_looked_up(tmp_path, monkeypatch):
    monkeypatch.setattr(blank_cards, "_lookup", lambda _names: {"quest reminder": HELPER})

    [card], unknown = blank_cards.complete_blank_cards(
        tmp_path, [_copy("Quest Reminder", type_line="")]
    )

    assert card["isGamePiece"] and not unknown
