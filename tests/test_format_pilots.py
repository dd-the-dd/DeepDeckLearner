"""Format pilots: every imported Legacy/Commander deck joins its format's automatic pilot."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from deepdeck_learner import deck_workshop, format_pilots
from deepdeck_learner.agent_studio import create_agent, find_agent, list_agents, update_agent
from deepdeck_learner.app import create_app
from deepdeck_learner.format_pilots import (
    PlaybookPrecompiler,
    attach_decks,
    deck_downloaded,
    deck_imported,
    find_format_pilot,
)


def _snapshot(root: Path, deck_id: str, game_format: str = "legacy", quantity: int = 60) -> None:
    path = root / ".deepdeck" / "decks" / f"{deck_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cards = (
        [
            {
                "id": "island",
                "cardId": "island",
                "name": "Island",
                "typeLine": "Basic Land — Island",
                "section": "main",
                "quantity": quantity,
                "rules": [],
            }
        ]
        if quantity
        else []
    )
    path.write_text(
        json.dumps(
            {
                "id": deck_id,
                "name": f"Deck {deck_id}",
                "version": 1,
                "format": game_format,
                "cards": cards,
            }
        ),
        "utf-8",
    )


def _pilots(root: Path) -> list[dict[str, Any]]:
    return [agent for agent in list_agents(root) if "format-pilot" in agent["tags"]]


def test_imported_decks_join_one_pilot_per_format_that_supports_the_playbook_variant(
    tmp_path: Path,
) -> None:
    _snapshot(tmp_path, "legacy-a")
    _snapshot(tmp_path, "legacy-b")
    _snapshot(tmp_path, "edh-a", "commander", 100)
    _snapshot(tmp_path, "empty", quantity=0)
    _snapshot(tmp_path, "modern-a", "modern")

    assert attach_decks(tmp_path, ["legacy-a", "edh-a", "empty", "modern-a", "missing"]) == [
        "edh-a",
        "legacy-a",
    ]
    assert attach_decks(tmp_path, ["legacy-b", "legacy-a"]) == ["legacy-b"]

    legacy = find_format_pilot(tmp_path, "legacy")
    commander = find_format_pilot(tmp_path, "commander")
    assert legacy is not None and commander is not None
    assert (legacy["name"], legacy["deckVersionIds"]) == ("Legacy pilot", ["legacy-a", "legacy-b"])
    assert (commander["name"], commander["deckVersionIds"]) == ("Commander pilot", ["edh-a"])
    # The Play pickers' Playbook variant (`supportsPlaybookVariant`): a plain pilot.
    assert "benchmark-opponent" not in legacy["tags"]
    assert not (legacy["strategyGraph"].get("playbook") or {}).get("enabled")
    assert len(_pilots(tmp_path)) == 2


def test_a_renamed_pilot_is_reused_and_user_agents_are_left_alone(tmp_path: Path) -> None:
    for deck in ("a", "b", "mine"):
        _snapshot(tmp_path, deck)
    attach_decks(tmp_path, ["a"])
    pilot = find_format_pilot(tmp_path, "legacy")
    assert pilot is not None
    update_agent(tmp_path, pilot["id"], {"name": "My autopilot"})
    user = create_agent(tmp_path, {"name": "Tempo", "format": "legacy", "deckVersionIds": ["mine"]})

    # A deck with its own pilot joins the general pilot too; the user's agent is left as it is.
    assert attach_decks(tmp_path, ["b", "mine"]) == ["b", "mine"]

    assert [agent["name"] for agent in _pilots(tmp_path)] == ["My autopilot"]
    assert find_agent(tmp_path, pilot["id"])[1]["deckVersionIds"] == ["a", "b", "mine"]
    assert find_agent(tmp_path, user["id"])[1]["revision"] == 1


def test_a_deck_removed_from_the_pilot_is_not_added_back(tmp_path: Path) -> None:
    _snapshot(tmp_path, "a")
    _snapshot(tmp_path, "b")
    attach_decks(tmp_path, ["a", "b"])
    pilot = find_format_pilot(tmp_path, "legacy")
    assert pilot is not None
    update_agent(tmp_path, pilot["id"], {"deckVersionIds": ["b"]})

    assert attach_decks(tmp_path, ["a", "b"]) == []
    assert find_agent(tmp_path, pilot["id"])[1]["deckVersionIds"] == ["b"]


def test_an_import_queues_the_playbook_compile_and_never_fails(tmp_path: Path, monkeypatch) -> None:
    _snapshot(tmp_path, "a")
    queued: list[list[str]] = []
    monkeypatch.setattr(format_pilots, "queue_compiles", lambda root, ids: queued.append(list(ids)))
    assert deck_imported(tmp_path, ["a", None]) == ["a"]
    assert queued == [["a"]]

    def broken(root: Path, deck_ids: Any) -> list[str]:
        raise ValueError("disk full")

    monkeypatch.setattr(format_pilots, "attach_decks", broken)
    assert deck_imported(tmp_path, ["b"]) == []


def test_the_precompiler_compiles_once_and_survives_an_engine_failure(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    def compile_playbook(manager: Any, deck_id: str, engine_url: str) -> None:
        calls.append((deck_id, engine_url))
        if deck_id == "down":
            raise ConnectionError("Engine unavailable")

    precompiler = PlaybookPrecompiler(
        SimpleNamespace(root=tmp_path),
        lambda: "http://127.0.0.1:8787",
        compile_playbook=compile_playbook,
        delay=0,
        pause=0,
    )
    precompiler.compile_one("down")  # Logged, not raised: compiled at the first Playbook match.
    precompiler.compile_one("a")
    assert calls == [("down", "http://127.0.0.1:8787"), ("a", "http://127.0.0.1:8787")]


def test_compile_uses_the_batch_worker_deck_and_name(tmp_path: Path, monkeypatch) -> None:
    from deepdeck_learner import deck_playbooks

    _snapshot(tmp_path, "a")
    seen: dict[str, Any] = {}
    manager = SimpleNamespace(
        root=tmp_path,
        _cached_playtest_deck=lambda deck_id, fmt: ("Deck a · v1 · a", [{"name": "Island"}]),
        _refresh_playtest_deck_rules=lambda url, deck_id, cards: [
            {**c, "compiled": True} for c in cards
        ],
    )
    monkeypatch.setattr(
        deck_playbooks,
        "ensure_deck_playbook",
        lambda root, deck_id, name, cards, log=None: seen.update(name=name, cards=cards),
    )
    format_pilots.compile_deck_playbook(manager, "a", "http://127.0.0.1:8787")
    assert seen == {"name": "Deck a", "cards": [{"name": "Island", "compiled": True}]}


def test_startup_backfill_attaches_every_deck_and_lists_missing_playbooks(
    tmp_path: Path,
) -> None:
    _snapshot(tmp_path, "a")
    _snapshot(tmp_path, "edh", "commander", 100)
    _snapshot(tmp_path, "owned")
    create_agent(tmp_path, {"name": "Tempo", "format": "legacy", "deckVersionIds": ["owned"]})
    precompiler = PlaybookPrecompiler(
        SimpleNamespace(root=tmp_path), lambda: "http://127.0.0.1:8787"
    )

    # A deck with its own pilot ("owned") joins the general pilot, which compiles its playbook.
    assert precompiler.backfill() == ["edh", "a", "owned"]
    assert precompiler.backfill() == ["edh", "a", "owned"]  # Idempotent: no new deck.
    legacy = find_format_pilot(tmp_path, "legacy")
    assert legacy is not None and legacy["deckVersionIds"] == ["a", "owned"]
    assert len(_pilots(tmp_path)) == 2


def _island(name: str) -> dict[str, object]:
    return {
        "id": f"printing-{name}",
        "oracle_id": f"oracle-{name}",
        "name": name,
        "type_line": "Basic Land — Island",
        "oracle_text": "",
        "mana_cost": "",
        "cmc": 0,
        "colors": [],
        "color_identity": ["U"],
        "keywords": [],
        "layout": "normal",
        "image_uris": {"normal": "https://cards.example/island.jpg"},
    }


def test_routes_attach_a_filled_local_deck_and_deleting_it_drops_it(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(deck_workshop, "_scryfall_card", _island)
    client = TestClient(create_app(tmp_path))
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    created = client.post(
        "/api/v1/deck-workshop/decks", headers=headers, json={"name": "Blank", "format": "legacy"}
    ).json()
    assert find_format_pilot(tmp_path, "legacy") is None  # Empty: it joins once it has cards.

    filled = client.put(
        f"/api/v1/deck-workshop/decks/{created['id']}",
        headers=headers,
        json={"cards": [{"name": "Island", "quantity": 60, "section": "main"}]},
    )
    assert filled.status_code == 200
    pilot = find_format_pilot(tmp_path, "legacy")
    assert pilot is not None and pilot["deckVersionIds"] == [created["id"]]

    _snapshot(tmp_path, "league-v1")
    assert (
        client.post("/api/v1/catalog/decks/league-v1/download", headers=headers).status_code == 200
    )
    assert find_agent(tmp_path, pilot["id"])[1]["deckVersionIds"] == [created["id"], "league-v1"]

    removed = client.delete(f"/api/v1/deck-workshop/decks/{created['id']}", headers=headers)
    assert removed.status_code == 200, removed.text
    assert find_agent(tmp_path, pilot["id"])[1]["deckVersionIds"] == ["league-v1"]


def test_the_backlog_waits_while_games_play_but_imports_do_not(tmp_path: Path) -> None:
    compiled: list[str] = []
    answers = iter([True, True, False])  # The competition ends after two checks.
    checks: list[bool] = []

    def busy() -> bool:
        checks.append(next(answers))
        return checks[-1]

    precompiler = PlaybookPrecompiler(
        SimpleNamespace(root=tmp_path),
        lambda: "http://127.0.0.1:8787",
        compile_playbook=lambda manager, deck_id, url, **_kw: compiled.append(deck_id),
        pause=0.01,
        busy=busy,
    )
    precompiler._urgent.append("imported")
    precompiler._backlog.append("old")
    precompiler._drain()
    assert compiled == ["imported", "old"]
    assert checks == [True, True, False]  # Only the backlog deck asked, and waited.


def test_a_game_that_starts_stops_the_backlog_compile_and_takes_it_up_after(tmp_path: Path) -> None:
    """A match is never queued behind the startup backlog: the running backlog compile stops
    as soon as a game is queued, and resumes once the games are over."""
    from deepdeck_learner.format_pilots import CompilePreempted

    games = iter([False, True, True, False])  # Free, then a game is queued, then it ends.
    attempts: list[str] = []

    def busy() -> bool:
        return next(games, False)

    def compile_playbook(manager: Any, deck_id: str, url: str, *, stop: Any = None) -> None:
        attempts.append(deck_id)
        if stop is not None and stop():
            raise CompilePreempted(deck_id)

    precompiler = PlaybookPrecompiler(
        SimpleNamespace(root=tmp_path),
        lambda: "http://127.0.0.1:8787",
        compile_playbook=compile_playbook,
        pause=0.01,
        busy=busy,
    )
    precompiler._backlog.extend(["old-1"])
    precompiler._queued.add("old-1")
    precompiler._drain()
    assert attempts == ["old-1", "old-1"]  # Stopped once by the game, then compiled.
    assert not precompiler._queued and not precompiler._backlog


def test_a_stopped_child_compile_releases_its_lock(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    import sys

    from deepdeck_learner import format_pilots
    from deepdeck_learner.deck_playbooks import LOCK_FILE, deck_playbook_directory
    from deepdeck_learner.format_pilots import CompilePreempted, compile_in_child

    lock = deck_playbook_directory(tmp_path, "deck-1") / LOCK_FILE
    lock.parent.mkdir(parents=True, exist_ok=True)
    # A compile that takes its lock and then runs until it is stopped, whatever the machine.
    script = (
        "import os, pathlib, time; "
        f"pathlib.Path({str(lock)!r}).write_text(str(os.getpid())); time.sleep(120)"
    )
    real = subprocess.Popen
    monkeypatch.setattr(
        format_pilots.subprocess, "Popen", lambda _args, **kw: real([sys.executable, "-c", script], **kw)
    )
    with pytest.raises(CompilePreempted):
        compile_in_child(tmp_path, "deck-1", "Slow", [], timeout=120, stop=lock.exists)
    assert not lock.exists()


def test_a_background_compile_runs_apart_and_reports_its_failure(tmp_path: Path) -> None:
    from deepdeck_learner.format_pilots import compile_in_child

    with pytest.raises(RuntimeError):
        compile_in_child(tmp_path, "not a deck/..", "Broken", [], timeout=120)
    with pytest.raises(TimeoutError):
        compile_in_child(tmp_path, "deck-1", "Slow", [], timeout=0.001)


def test_a_legacy_deck_changed_to_open_joins_the_open_pilot(tmp_path: Path) -> None:
    _snapshot(tmp_path, "casual", quantity=40)
    attach_decks(tmp_path, ["casual"])
    _snapshot(tmp_path, "casual", "open", 40)

    assert attach_decks(tmp_path, ["casual"]) == ["casual"]
    assert attach_decks(tmp_path, ["casual"]) == []

    pilot = find_format_pilot(tmp_path, "open")
    assert pilot is not None
    assert (pilot["name"], pilot["deckVersionIds"]) == ("Open pilot", ["casual"])


def test_a_deck_downloaded_again_after_its_copy_was_gone_joins_the_pilot_again(
    tmp_path: Path,
) -> None:
    _snapshot(tmp_path, "sefris", "commander", 100)
    _snapshot(tmp_path, "toph", "commander", 100)
    deck_imported(tmp_path, ["sefris", "toph"])
    pilot = find_format_pilot(tmp_path, "commander")
    assert pilot is not None
    (tmp_path / ".deepdeck" / "decks" / "sefris.json").unlink()
    update_agent(tmp_path, pilot["id"], {"deckVersionIds": ["toph"]})

    _snapshot(tmp_path, "sefris", "commander", 100)
    assert deck_downloaded(tmp_path, "sefris") == ["sefris"]
    assert find_agent(tmp_path, pilot["id"])[1]["deckVersionIds"] == ["toph", "sefris"]
