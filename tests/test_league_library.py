from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from deepdeck_learner import deck_sync, league_library
from deepdeck_learner.competitions import CompetitionService
from deepdeck_learner.deck_workshop import create_deck, find_deck, store_workspace, update_deck


class League:
    """The League routes the Decks page uses, in memory."""

    def __init__(self) -> None:
        self.decks = [
            {"id": "L1", "name": "Storm", "tags": ["meta"], "workspaceSessionId": "W1"},
            {"id": "L2", "name": "Tempo", "tags": ["contender"], "workspaceSessionId": "W2"},
            {
                "id": "L3",
                "name": "Brew",
                "tags": ["contender", "draft"],
                "workspaceSessionId": "W3",
            },
            {"id": "L4", "name": "Old", "tags": [], "workspaceSessionId": "W4"},
        ]
        self.labels = {"L1": {"tags": ["meta"], "collections": ["friday"]}}
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, _client: Any, method: str, path: str, payload: Any = None) -> Any:
        self.calls.append((method, path, payload))
        if path.startswith("me/decks?"):
            # An older League ignores the tag filter: the Learner filters too.
            return {"items": self.decks, "pagination": {"totalPages": 1}}
        if path == "me/deck-folders":
            return [{"id": "F1", "name": "Legacy", "parentId": None}]
        if path == "me/entity-labels":
            return {"items": [{"kind": "deck", "id": k, **v} for k, v in self.labels.items()]}
        if path.startswith("me/entity-labels/deck/"):
            self.labels[path.rsplit("/", 1)[1]] = payload
            return payload
        return {}


@pytest.fixture
def league(monkeypatch: pytest.MonkeyPatch) -> League:
    fake = League()

    @contextmanager
    def client(_root: Path):
        yield SimpleNamespace()

    monkeypatch.setattr(league_library, "deck_sync_client", client)
    monkeypatch.setattr(league_library, "request", fake)
    return fake


def linked_deck(root: Path, league_id: str, tags: list[str] | None = None) -> str:
    deck = create_deck(root, {"name": f"Local {league_id}", "format": "legacy", "tags": tags or []})
    stored = find_deck(root, deck["id"])
    stored["sync"] = {"deckId": league_id, "workspaceId": f"W{league_id[1:]}"}
    store_workspace(root, stored)
    return str(deck["id"])


def test_library_marks_local_copies_and_takes_the_league_tags(
    tmp_path: Path, league: League
) -> None:
    local = linked_deck(tmp_path, "L1", ["old"])

    result = league_library.library(tmp_path, ["meta", "contender"])

    assert [d["id"] for d in result["decks"]] == ["L1", "L2", "L3"]
    assert result["decks"][0]["localDeckId"] == local
    assert result["decks"][1]["localDeckId"] is None
    assert find_deck(tmp_path, local)["tags"] == ["meta"]
    assert result["folders"][0]["name"] == "Legacy"
    assert (
        "GET",
        "me/decks?page=1&pageSize=100&tag=meta&tag=contender&match=any",
        None,
    ) in league.calls


def test_all_of_the_tags(tmp_path: Path, league: League) -> None:
    result = league_library.library(tmp_path, ["contender", "draft"], "all")
    assert [d["id"] for d in result["decks"]] == ["L3"]


def test_tags_are_added_and_removed_on_the_whole_selection(tmp_path: Path, league: League) -> None:
    alone = create_deck(tmp_path, {"name": "Offline", "format": "legacy", "tags": ["draft"]})["id"]

    result = league_library.set_tags(
        tmp_path, ["L1", "L2"], [alone], add=["Contender"], remove=["draft", "meta"]
    )

    assert league.labels["L1"] == {"tags": ["contender"], "collections": ["friday"]}
    assert league.labels["L2"] == {"tags": ["contender"], "collections": []}
    assert result["tags"][alone] == ["contender"]
    assert find_deck(tmp_path, alone)["tags"] == ["contender"]


def test_pull_by_tag_leaves_draft_decks_out_and_skips_local_changes(
    tmp_path: Path, league: League, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulled: list[str] = []

    def fake_import(
        root: Path, workspace: str, *, deck_id: str | None = None, **_: Any
    ) -> dict[str, Any]:
        if workspace == "W2":
            raise deck_sync.DeckSyncConflict("This deck has local changes.")
        pulled.append(workspace)
        return create_deck(root, {"name": workspace, "format": "legacy"})

    monkeypatch.setattr(league_library, "import_server_workspace", fake_import)

    report = league_library.pull(tmp_path, ["meta", "contender"])

    assert pulled == ["W1"]
    assert [s["id"] for s in report["skipped"]] == ["L2"]
    assert find_deck(tmp_path, report["pulled"][0]["localDeckId"])["tags"] == ["meta"]
    # A draft deck is pulled when asked for by name.
    assert league_library.pull(tmp_path, league_ids=["L3"])["pulled"][0]["id"] == "L3"


def test_key_cards_are_saved_and_sent_with_the_deck(tmp_path: Path) -> None:
    deck = create_deck(tmp_path, {"name": "Keys", "format": "legacy"})
    before = deck_sync.content_fingerprint(find_deck(tmp_path, deck["id"]))
    update_deck(tmp_path, deck["id"], {"keyCards": ["Brainstorm", "Daze"]})
    stored = find_deck(tmp_path, deck["id"])

    assert stored["keyCards"] == ["Brainstorm", "Daze"]
    assert deck_sync._payload(stored)["state"]["keyCards"] == ["Brainstorm", "Daze"]
    assert deck_sync.content_fingerprint(stored) != before
    with pytest.raises(ValueError):
        update_deck(tmp_path, deck["id"], {"keyCards": ["a", "b", "c", "d"]})


def test_a_random_draw_never_picks_a_draft_deck(tmp_path: Path) -> None:
    decks = tmp_path / ".deepdeck" / "decks"
    decks.mkdir(parents=True)
    (decks / "a.json").write_text('{"tags": ["Draft"]}', encoding="utf-8")
    (decks / "b.json").write_text('{"tags": ["meta"]}', encoding="utf-8")
    owner = SimpleNamespace(root=tmp_path)

    assert CompetitionService._is_draft(owner, "a")
    assert not CompetitionService._is_draft(owner, "b")
    assert not CompetitionService._is_draft(owner, "missing")


def test_a_deck_the_league_will_not_delete_with_a_key_is_reported(
    tmp_path: Path, league: League, monkeypatch: pytest.MonkeyPatch
) -> None:
    from deepdeck_learner.league_account import LeagueAuthenticationError

    def refuse(_client: Any, method: str, path: str, payload: Any = None) -> Any:
        if method == "DELETE" and path.startswith("me/decks/"):
            raise LeagueAuthenticationError("A DDL session is required")
        return {}

    monkeypatch.setattr(league_library, "request", refuse)
    report = league_library.delete_league_decks(tmp_path, ["L1"], ["F1"])
    assert report["deleted"] == ["F1"]
    assert report["refused"] == [
        {"id": "L1", "reason": league_library.NOT_SIGNED_IN, "signInRequired": True}
    ]
