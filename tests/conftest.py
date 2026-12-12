import pytest

from deepdeck_learner import card_models, deck_legality


@pytest.fixture(autouse=True)
def _offline_card_legalities(monkeypatch):
    """Tests never ask Scryfall for the banned list nor the DeepDeck site for P/T."""
    monkeypatch.setattr(deck_legality, "_request_collection", lambda names: [])
    # No background refresh thread may outlive a test and reach the real Scryfall.
    monkeypatch.setattr(deck_legality, "refresh_later", lambda root, keys: None)
    monkeypatch.setattr(card_models, "_request_site_characteristics", lambda ids: {})
