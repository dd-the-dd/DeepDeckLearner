from __future__ import annotations

import json
from pathlib import Path

from deepdeck_learner.agent_studio import create_agent, find_agent
from deepdeck_learner.deck_workshop import create_deck, find_deck, store_workspace, update_deck
from deepdeck_learner.replaced_downloads import replace_downloads, replaced_folder


def _download(root: Path, version_id: str, league_id: str, game_format: str = "legacy") -> Path:
    path = root / ".deepdeck" / "decks" / f"{version_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cards = [{"name": "Island", "quantity": 60, "section": "main"}]
    deck = {"id": version_id, "deckId": league_id, "name": "Tempo", "format": game_format}
    path.write_text(json.dumps({**deck, "version": 1, "cards": cards}), encoding="utf-8")
    return path


def _synchronized(root: Path, league_id: str) -> str:
    deck = create_deck(root, {"name": "Tempo", "format": "legacy"})
    stored = find_deck(root, deck["id"])
    stored["cards"] = [{"name": "Island", "quantity": 60, "section": "main", "tags": []}]
    stored["sync"] = {"deckId": league_id, "workspaceId": "W1"}
    store_workspace(root, stored)
    return str(deck["id"])


def test_a_synchronized_deck_replaces_its_lists_and_agents_follow(tmp_path: Path) -> None:
    old, newer = _download(tmp_path, "v1", "L1"), _download(tmp_path, "v2", "L1")
    other = _download(tmp_path, "v3", "someone-else")
    agent = create_agent(
        tmp_path, {"name": "Pilot", "format": "legacy", "deckVersionIds": ["v1", "v2", "v3"]}
    )
    local = _synchronized(tmp_path, "L1")
    assert replace_downloads(tmp_path) == {"v1": local, "v2": local}
    assert not old.exists() and not newer.exists() and other.exists()
    assert {path.stem for path in replaced_folder(tmp_path).glob("*.json")} == {"v1", "v2"}
    assert find_agent(tmp_path, agent["id"])[1]["deckVersionIds"] == [local, "v3"]
    assert replace_downloads(tmp_path) == {}


def test_a_list_of_the_deck_in_another_format_stays(tmp_path: Path) -> None:
    path = _download(tmp_path, "v1", "L1", "commander")
    _synchronized(tmp_path, "L1")
    assert replace_downloads(tmp_path) == {}
    assert path.exists()


def test_a_list_an_unfinished_competition_draws_stays(tmp_path: Path) -> None:
    path = _download(tmp_path, "v1", "L1")
    local = _synchronized(tmp_path, "L1")
    update_deck(tmp_path, local, {"name": "Renamed"})
    assert replace_downloads(tmp_path, {"v1"}) == {}
    assert path.exists()
