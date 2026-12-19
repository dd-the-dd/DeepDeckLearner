"""Game positions: the file format, the positions folder and the routes that start a table.

Every position here is hand-built for the test.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deepdeck_learner import game_positions
from deepdeck_learner.app import create_app
from deepdeck_learner.game_positions import PositionError
from deepdeck_learner.jobs import JobManager

# Seat 1 has lethal on board: an unblocked 3/3 against an opponent at 3 life.
LETHAL: dict[str, Any] = {
    "schemaVersion": "deepdeck-position/v1",
    "name": "Lethal on board",
    "goal": "Win this turn.",
    "turnLimit": 1,
    "turn": 4,
    "activePlayer": 1,
    "step": "precombatMain",
    "players": [
        {
            "name": "You",
            "life": 5,
            "hand": ["Lightning Bolt"],
            "library": ["Mountain", "Forest"],
            "battlefield": [
                "Mountain",
                {"card": "Grizzly Bears", "id": "bears", "counters": {"+1/+1": 1}},
                {"card": "Rancor", "attachedTo": "bears"},
                {
                    "token": {"name": "Goblin", "typeLine": "Creature — Goblin",
                              "power": "1", "toughness": "1"},
                    "summoningSick": True,
                },
                {"card": "Grizzly Bears", "owner": 2, "tapped": True, "enterTriggers": True},
            ],
        },
        {"name": "Opponent", "life": 3, "counters": {"poison": 2}},
    ],
}


def fake_card(name: str) -> dict[str, Any]:
    slug = name.casefold().replace(" ", "-")
    return {"cardId": f"id-{slug}", "name": name, "typeLine": "Creature", "oracleText": ""}


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """No Scryfall and no Engine: names resolve to fake cards, rules are left empty."""
    resolved: list[str] = []

    def resolve(names: list[str]) -> dict[str, dict[str, Any]]:
        resolved.extend(names)
        return {name.casefold(): fake_card(name) for name in names if name != "Nonexistent Card"}

    monkeypatch.setattr(game_positions, "_resolve_cards", resolve)
    monkeypatch.setattr(game_positions, "refresh_playtest_deck", lambda root, url, version, cards: cards)
    monkeypatch.setattr(game_positions, "compile_oracle_rules", lambda root, url, cards: {})
    return resolved


def configure(root: Path, folder: Path, files: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, value in files.items():
        (folder / name).write_text(
            value if isinstance(value, str) else json.dumps(value), encoding="utf-8"
        )
    game_positions.save_positions_folder(root, str(folder))


def test_a_hand_built_position_maps_to_the_engine_request(tmp_path: Path, offline: list[str]) -> None:
    position = game_positions.validate_position(LETHAL)
    prepared = game_positions.prepare_position(
        tmp_path, "http://127.0.0.1:1", position, ["local-human", "batch-seat-2"]
    )
    engine = prepared["position"]
    assert prepared["maxTurns"] == 4
    assert engine["turnNumber"] == 4 and engine["activePlayerId"] == "local-human"
    assert engine["step"] == "precombatMain" and engine["beginStep"] is False
    you, opponent = engine["players"]
    assert you["life"] == 5 and opponent["counters"] == {"poison": 2}
    assert [card["definitionId"] for card in you["library"]] == ["id-mountain", "id-forest"]
    land, bears, rancor, goblin, borrowed = you["battlefield"]
    assert land == {"definitionId": "id-mountain", "noEnterTriggers": True}
    assert bears["localId"] == "bears" and bears["counters"] == {"+1/+1": 1}
    assert rancor["attachedTo"] == "bears"
    assert goblin["isToken"] is True and goblin["enteredThisTurn"] is True
    assert goblin["definition"]["typeLine"] == "Token Creature — Goblin"
    assert goblin["definition"]["power"] == "1"
    assert borrowed == {"definitionId": "id-grizzly-bears", "ownerId": "batch-seat-2", "tapped": True}
    # One deck copy per listed card, in its owner's deck; the empty deck still gets a card.
    yours, theirs = prepared["decks"]
    assert sorted(card["id"] for card in yours) == sorted(
        ["id-lightning-bolt", "id-mountain", "id-mountain", "id-forest", "id-grizzly-bears", "id-rancor"]
    )
    assert [card["id"] for card in theirs] == ["id-grizzly-bears"]
    # Names are resolved once, then read from this computer's cache.
    game_positions.prepare_position(tmp_path, "http://127.0.0.1:1", position, ["a", "b"])
    assert sorted(offline) == sorted(set(offline))


def test_an_unknown_card_name_is_named_in_the_error(tmp_path: Path, offline: list[str]) -> None:
    position = game_positions.validate_position(
        {**LETHAL, "players": [{"hand": ["Nonexistent Card", "Island"]}, {}]}
    )
    with pytest.raises(PositionError, match="Unknown card name: Nonexistent Card"):
        game_positions.prepare_position(tmp_path, "http://127.0.0.1:1", position, ["a", "b"])
    # The names that were found are kept, so the next try only asks for the missing one.
    offline.clear()
    with pytest.raises(PositionError):
        game_positions.prepare_position(tmp_path, "http://127.0.0.1:1", position, ["a", "b"])
    assert offline == ["Nonexistent Card"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schemaVersion": "v0"}, "schemaVersion"),
        ({"surprise": 1}, "unknown field 'surprise'"),
        ({"step": "combatDamage"}, "step"),
        ({"turnLimit": 0}, "turnLimit"),
        ({"players": [LETHAL["players"][0]]}, "exactly two players"),
        ({"players": [{"hand": [{"card": "Island", "tapped": True}]}, {}]}, "unknown field 'tapped'"),
        ({"players": [{"battlefield": [{"card": "Rancor", "attachedTo": "nobody"}]}, {}]}, "nobody"),
        ({"players": [{"hand": [{"token": {"name": "X", "typeLine": "Creature"}}]}, {}]}, "tokens"),
        ({"players": [{"manaPool": ["Q"]}, {}]}, "manaPool"),
    ],
)
def test_invalid_positions_are_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(PositionError, match=message):
        game_positions.validate_position({**LETHAL, **change})


def test_the_folder_lists_positions_and_their_errors(tmp_path: Path) -> None:
    assert game_positions.list_positions(tmp_path) == {"folder": None, "positions": []}
    folder = tmp_path / "positions"
    configure(tmp_path, folder, {"lethal.json": LETHAL, "broken.json": "{", "notes.txt": "x"})
    (folder / "nested").mkdir()
    (folder / "nested" / "hidden.json").write_text(json.dumps(LETHAL), encoding="utf-8")
    listed = game_positions.list_positions(tmp_path)
    assert listed["folder"] == str(folder.resolve())
    assert [item["file"] for item in listed["positions"]] == ["broken.json", "lethal.json"]
    broken, lethal = listed["positions"]
    assert "valid JSON" in broken["error"]
    assert lethal["name"] == "Lethal on board" and lethal["goal"] == "Win this turn."
    assert lethal["turnLimit"] == 1
    assert [player["life"] for player in lethal["players"]] == [
        player["life"] for player in LETHAL["players"]
    ]
    assert "solved" not in lethal


def test_wins_of_seat_one_are_counted_by_file_and_solver(tmp_path: Path) -> None:
    folder = tmp_path / "positions"
    configure(tmp_path, folder, {"lethal.json": LETHAL})
    assert game_positions.position_results(tmp_path) == {}
    game_positions.record_solved(tmp_path, "lethal.json", "player")
    game_positions.record_solved(tmp_path, "lethal.json", "player")
    assert game_positions.record_solved(tmp_path, "lethal.json", "agent") == {"player": 2, "agent": 1}
    assert (tmp_path / ".deepdeck" / "position-results.json").is_file()
    listed = game_positions.list_positions(tmp_path)["positions"][0]
    assert listed["solved"] == {"player": 2, "agent": 1}
    with pytest.raises(ValueError):
        game_positions.record_solved(tmp_path, "lethal.json", "someone")
    (tmp_path / ".deepdeck" / "position-results.json").write_text("{", encoding="utf-8")
    assert game_positions.position_results(tmp_path) == {}


@pytest.mark.parametrize(
    "name",
    ["../outside.json", "..\\outside.json", "nested/hidden.json", "nested\\hidden.json",
     "/etc/outside.json", "C:\\outside.json", "..json", "missing.json", "", None, 3],
)
def test_a_file_outside_the_folder_is_refused(tmp_path: Path, name: Any) -> None:
    folder = tmp_path / "positions"
    configure(tmp_path, folder, {"lethal.json": LETHAL})
    (tmp_path / "outside.json").write_text(json.dumps(LETHAL), encoding="utf-8")
    (folder / "nested").mkdir()
    (folder / "nested" / "hidden.json").write_text(json.dumps(LETHAL), encoding="utf-8")
    with pytest.raises(PositionError):
        game_positions.position_path(tmp_path, name)
    assert game_positions.position_path(tmp_path, "lethal.json") == (folder / "lethal.json").resolve()


def test_the_folder_must_exist_and_be_absolute(tmp_path: Path) -> None:
    with pytest.raises(PositionError, match="absolute"):
        game_positions.save_positions_folder(tmp_path, "relative/folder")
    with pytest.raises(PositionError, match="does not exist"):
        game_positions.save_positions_folder(tmp_path, str(tmp_path / "missing"))
    assert game_positions.save_positions_folder(tmp_path, "")["folder"] is None


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: list[str]) -> TestClient:
    monkeypatch.setattr(JobManager, "_run", lambda self, job: None)
    return TestClient(create_app(tmp_path))


def headers(client: TestClient) -> dict[str, str]:
    return {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}


def test_routes_set_the_folder_list_it_and_start_a_table(tmp_path: Path, client: TestClient) -> None:
    assert client.get("/api/v1/positions").json() == {"folder": None, "positions": []}
    folder = tmp_path / "positions"
    folder.mkdir()
    (folder / "lethal.json").write_text(json.dumps(LETHAL), encoding="utf-8")
    assert client.put("/api/v1/positions/folder", json={"folder": str(folder)}).status_code == 403
    response = client.put("/api/v1/positions/folder", json={"folder": str(folder)}, headers=headers(client))
    assert response.status_code == 200
    assert [item["name"] for item in client.get("/api/v1/positions").json()["positions"]] == [
        "Lethal on board"
    ]
    agent_id = "programmatic-0123456789ab"
    agent = tmp_path / ".deepdeck" / "agents" / agent_id / "agent.json"
    agent.parent.mkdir(parents=True)
    agent.write_text(
        json.dumps({"schemaVersion": "deepdeck-programmatic-agent/v1", "name": "Pilot",
                    "format": "commander", "deckVersionIds": ["d"]}),
        encoding="utf-8",
    )
    started = client.post(
        "/api/v1/positions/start",
        json={"file": "lethal.json", "engine_url": "http://127.0.0.1:8787",
              "seats": [{"kind": "human"}, {"kind": "agent", "agent_id": agent_id}]},
        headers=headers(client),
    )
    assert started.status_code == 202, started.text
    job = started.json()
    assert job["kind"] == "playtest.table" and job["label"] == "Position · Lethal on board"
    assert job["details"]["position"]["goal"] == "Win this turn."
    spec = json.loads(
        (tmp_path / ".deepdeck" / "batches" / job["details"]["batchId"] / "batch-spec.json")
        .read_text(encoding="utf-8")
    )
    assert spec["maxTurns"] == 4 and spec["startingSeat"] == 1 and spec["games"] == 1
    assert spec["position"]["activePlayerId"] == "local-human"
    assert spec["position"]["players"][1]["playerId"] == "batch-seat-2"
    assert [seat["kind"] for seat in spec["seats"]] == ["human", "agent"]
    assert spec["seats"][1]["agentId"] == agent_id
    assert job["details"]["positionSeats"] == [
        {"kind": "human", "playerId": "local-human"},
        {"kind": "agent", "agent_id": agent_id, "playerId": "batch-seat-2"},
    ]


@pytest.mark.parametrize("name", ["../outside.json", "..\\outside.json", "nested/x.json", "C:\\x.json"])
def test_start_refuses_a_path_out_of_the_folder(tmp_path: Path, client: TestClient, name: str) -> None:
    folder = tmp_path / "positions"
    configure(tmp_path, folder, {"lethal.json": LETHAL})
    (tmp_path / "outside.json").write_text(json.dumps(LETHAL), encoding="utf-8")
    response = client.post(
        "/api/v1/positions/start",
        json={"file": name, "seats": [{"kind": "human"}, {"kind": "human"}]},
        headers=headers(client),
    )
    assert response.status_code == 422
    assert "positions folder" in response.json()["detail"]
    assert not (tmp_path / ".deepdeck" / "batches").exists()


def test_browse_lists_subfolders_with_their_position_counts(tmp_path: Path) -> None:
    base = tmp_path / "library"
    (base / "studies").mkdir(parents=True)
    (base / "studies" / "one.json").write_text(json.dumps(LETHAL), encoding="utf-8")
    (base / "studies" / "two.json").write_text("{}", encoding="utf-8")
    (base / "studies" / "notes.txt").write_text("x", encoding="utf-8")
    (base / "studies" / "deeper").mkdir()
    (base / "empty").mkdir()
    (base / ".hidden").mkdir()
    (base / "top.json").write_text("{}", encoding="utf-8")
    listing = game_positions.browse_folders(str(base))
    assert listing["path"] == str(base.resolve())
    assert listing["parent"] == str(base.resolve().parent)
    assert listing["positions"] == 1
    # Only folders, never files; hidden ones are left out; each with its .json count.
    assert [(item["name"], item["positions"]) for item in listing["folders"]] == [
        ("empty", 0),
        ("studies", 2),
    ]
    assert game_positions.browse_folders(listing["folders"][1]["path"])["folders"][0]["name"] == "deeper"


def test_browse_starts_at_the_drives_or_home_and_refuses_bad_paths(tmp_path: Path) -> None:
    start = game_positions.browse_folders(None)
    assert start["path"] is None and start["folders"]
    assert all(Path(item["path"]).is_absolute() for item in start["folders"])
    for bad in ("relative/folder", str(tmp_path / "missing"), str(tmp_path / "file.json"), 3):
        if bad == str(tmp_path / "file.json"):
            (tmp_path / "file.json").write_text("{}", encoding="utf-8")
        with pytest.raises(PositionError):
            game_positions.browse_folders(bad)


def test_browse_route_needs_the_local_token(tmp_path: Path, client: TestClient) -> None:
    (tmp_path / "picked" / "inner").mkdir(parents=True)
    assert client.get("/api/v1/positions/browse", params={"path": str(tmp_path / "picked")}).status_code == 403
    response = client.get(
        "/api/v1/positions/browse", params={"path": str(tmp_path / "picked")}, headers=headers(client)
    )
    assert response.status_code == 200
    assert [item["name"] for item in response.json()["folders"]] == ["inner"]
    missing = client.get(
        "/api/v1/positions/browse", params={"path": str(tmp_path / "nope")}, headers=headers(client)
    )
    assert missing.status_code == 422
