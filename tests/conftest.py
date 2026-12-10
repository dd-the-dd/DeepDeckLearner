import pytest

from deepdeck_learner import deck_legality


@pytest.fixture(autouse=True)
def _offline_card_legalities(monkeypatch):
    """Tests never ask Scryfall for the banned list."""
    monkeypatch.setattr(deck_legality, "_request_collection", lambda names: [])
