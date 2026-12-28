import pytest

from deepdeck_learner import card_models, deck_legality, format_pilots


@pytest.fixture(autouse=True)
def _offline_card_legalities(monkeypatch):
    """Tests never ask Scryfall for the banned list nor the DeepDeck site for P/T."""
    monkeypatch.setattr(deck_legality, "_request_collection", lambda names: [])
    # No background refresh thread may outlive a test and reach the real Scryfall.
    monkeypatch.setattr(deck_legality, "refresh_later", lambda root, keys: None)
    monkeypatch.setattr(card_models, "_request_site_characteristics", lambda ids: {})
    # No format-pilot backfill or playbook compile may run in the background and reach an Engine.
    monkeypatch.setattr(format_pilots, "BACKGROUND", False)
    # Scheduling must not depend on the test machine's free memory.
    monkeypatch.setenv("DEEPDECK_MEMORY_RESERVE_MB", "0")
    # Nets made by a test stay in it.
    monkeypatch.setenv("DEEPDECK_NET_STORE", "0")
