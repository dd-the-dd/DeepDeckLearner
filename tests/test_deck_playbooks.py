"""Shared per-deck playbooks: keying, staleness, per-card rules changes and the Playbook seat."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agent_studio import _deck
from test_playbook import compiled

from deepdeck_examples import local_batch
from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.playbook.compiler import (
    card_rules,
    changed_cards,
    playbook_key,
    stale_reason,
)
from deepdeck_examples.playbook.runtime import LEVERS
from deepdeck_examples.programmatic import load_programmatic_agent
from deepdeck_learner import deck_playbooks
from deepdeck_learner.agent_studio import create_agent, find_agent
from deepdeck_learner.app import create_app
from deepdeck_learner.deck_playbooks import (
    check_deck_playbook,
    deck_playbook_directory,
    deck_playbook_status,
    ensure_deck_playbook,
)
from deepdeck_learner.jobs import JobManager


def _cards(bolt_rules: list[Any] | None = None) -> list[dict[str, Any]]:
    bolt = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "rules": bolt_rules or [{"kind": "damage"}]}
    land = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "rules": []}
    return [dict(bolt) for _ in range(4)] + [dict(land) for _ in range(20)]


class FakeCompiler:
    """Stands in for the ~1 minute effect-graph compile: writes a small playbook with the real key."""

    calls = 0

    def __init__(self, decks: dict[str, Any], names: dict[str, str] | None = None) -> None:
        self.decks = decks

    def compile(self, deck_id: str, opponent: str | None, path: Path) -> Path:
        FakeCompiler.calls += 1
        book = compiled(None)
        book["key"] = playbook_key(deck_id, None, self.decks[deck_id], None)
        book["myDeck"] = {**book["myDeck"], "id": deck_id}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(book), "utf-8")
        return path


@pytest.fixture
def fake_compiler(monkeypatch):
    FakeCompiler.calls = 0
    monkeypatch.setattr(deck_playbooks, "PlaybookCompiler", FakeCompiler)
    return FakeCompiler


def test_the_key_carries_per_card_rules_and_names_the_changed_cards() -> None:
    before = playbook_key("deck", None, _cards(), None)
    after = playbook_key("deck", None, _cards([{"kind": "damage", "amount": 3}]), None)

    assert set(before["cardRules"]) == {"Bolt", "Mountain"}
    assert card_rules(_cards()) == before["cardRules"]
    assert before["rules"] != after["rules"]
    assert changed_cards(before, after) == ["Bolt"]
    assert changed_cards(before, playbook_key("deck", None, _cards()[:4], None)) == ["Mountain"]
    assert changed_cards({"rules": "x"}, after) == []  # older keys carry no per-card digests


def test_stale_reasons() -> None:
    key = playbook_key("deck", None, _cards(), None)
    book = {**compiled(None), "key": dict(key)}

    assert stale_reason(None, key) == "missing"
    assert stale_reason(book, key) is None
    assert stale_reason(book, playbook_key("deck", None, _cards([{"kind": "x"}]), None)) == "rules"
    assert stale_reason({**book, "key": {**key, "compiler": "old"}}, key) == "code"
    assert stale_reason({**book, "schema": "old"}, key) == "code"
    legacy = {k: v for k, v in key.items() if k != "cardRules"}
    assert stale_reason({**book, "key": legacy}, key) == "code"


def test_ensure_compiles_once_then_reuses_and_records_rules_changes(tmp_path, fake_compiler) -> None:
    assert deck_playbook_status(tmp_path, "deck-v1")["state"] == "missing"

    first = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", _cards())
    assert first["compiled"] and first["state"] == "current" and first["compiledAt"]
    assert Path(first["folder"]) == tmp_path / ".deepdeck" / "playbooks" / "deck-v1"
    assert (Path(first["folder"]) / "deck-v1__generic.json").is_file()
    warm = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", _cards())
    assert not warm["compiled"] and fake_compiler.calls == 1

    changed = _cards([{"kind": "damage", "amount": 3}])
    status = check_deck_playbook(tmp_path, "deck-v1", changed)
    assert status["state"] == "rules" and status["rulesChange"]["cards"] == ["Bolt"]
    seen = status["rulesChange"]["at"]
    assert check_deck_playbook(tmp_path, "deck-v1", changed)["rulesChange"]["at"] == seen
    assert deck_playbook_status(tmp_path, "deck-v1")["state"] == "rules"

    recompiled = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", changed)
    assert recompiled["compiled"] and recompiled["state"] == "current" and fake_compiler.calls == 2
    assert recompiled["rulesChange"]["cards"] == ["Bolt"]  # kept as history


def test_status_reports_older_code_without_calling_the_engine(tmp_path) -> None:
    folder = deck_playbook_directory(tmp_path, "deck-v1")
    folder.mkdir(parents=True)
    (folder / "deck-v1__generic.json").write_text(json.dumps(compiled(None)), "utf-8")  # test code versions

    assert deck_playbook_status(tmp_path, "deck-v1")["state"] == "code"
    with pytest.raises(ValueError):
        deck_playbook_directory(tmp_path, "../agents")


def test_a_failed_compile_is_recorded_and_raised(tmp_path, monkeypatch) -> None:
    class Broken(FakeCompiler):
        def compile(self, deck_id: str, opponent: str | None, path: Path) -> Path:
            raise RuntimeError("no lines")

    monkeypatch.setattr(deck_playbooks, "PlaybookCompiler", Broken)
    with pytest.raises(RuntimeError):
        ensure_deck_playbook(tmp_path, "deck-v1", "Burn", _cards())
    status = deck_playbook_status(tmp_path, "deck-v1")
    assert status["state"] == "missing" and "no lines" in status["error"]
    assert not (deck_playbook_directory(tmp_path, "deck-v1") / deck_playbooks.LOCK_FILE).exists()


def test_deck_playbook_routes(tmp_path, monkeypatch) -> None:
    _deck(tmp_path)
    client = TestClient(create_app(tmp_path))
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}

    assert client.get("/api/v1/decks/deck-v1/playbook").json()["state"] == "missing"
    assert client.get("/api/v1/decks/bad..id/playbook").status_code == 404
    assert client.post("/api/v1/decks/deck-v1/playbook/check", json={}).status_code == 403
    remote = client.post("/api/v1/decks/deck-v1/playbook/check", headers=headers,
                         json={"engineUrl": "http://example.com:8787"})
    assert remote.status_code == 422

    from deepdeck_learner import playbooks

    monkeypatch.setattr(playbooks, "_compiled_deck", lambda *_: ("Tempo", _cards()))
    checked = client.post("/api/v1/decks/deck-v1/playbook/check", headers=headers, json={})
    assert checked.status_code == 200 and checked.json()["state"] == "missing" and checked.json()["checkedAt"]


def test_shared_playbooks_steer_any_pilot_with_every_lever(tmp_path) -> None:
    _deck(tmp_path)
    policy = create_agent(tmp_path, {"name": "Plain Pilot", "format": "legacy", "deckVersionIds": ["deck-v1"]})
    directory, _ = find_agent(tmp_path, policy["id"])
    shared = deck_playbook_directory(tmp_path, "mine")
    shared.mkdir(parents=True)
    (shared / "mine__generic.json").write_text(json.dumps(compiled(None)), "utf-8")

    plain, _ = load_programmatic_agent(directory)
    variant, _ = load_programmatic_agent(directory, shared_playbooks=[shared])

    assert isinstance(plain, ForgeReferenceAgent) and plain._playbook is None
    assert isinstance(variant, ForgeReferenceAgent) and variant._playbook is not None
    assert set(variant._playbook.decks) == {"mine"} and variant._playbook.levers == LEVERS
    # Playbook v2: the same shared playbook, plus the cast scorer; neither other variant uses it.
    v2, _ = load_programmatic_agent(directory, shared_playbooks=[shared], cast_equity=True)
    assert isinstance(v2, ForgeReferenceAgent) and v2._playbook is not None and v2._cast_equity
    assert not plain._cast_equity and not variant._cast_equity


def _seat(agent_id: str, *, playbook: bool | str = False, decks: tuple[str, ...] = ("d1",)) -> dict[str, Any]:
    return {"agentId": agent_id, "name": agent_id, "policyPath": agent_id, "kind": "agent",
            **({"playbook": playbook} if playbook else {}),
            "decks": [{"id": deck, "name": deck.upper(), "cards": []} for deck in decks]}


def test_prepare_playbooks_compiles_the_drawn_decks_once_and_falls_back_on_failure(tmp_path, capsys) -> None:
    calls = []

    def ensure(_root, deck_id, _name, _cards, **_kwargs):
        calls.append(deck_id)
        if deck_id == "d2":
            raise RuntimeError("engine down")
        return {"folder": f"/books/{deck_id}", "compiled": True}

    seats = [_seat("a", playbook=True, decks=("d1", "d2", "d3")), _seat("a"), _seat("b", playbook=True)]
    spec = {"seats": seats}
    decks = [seats[0]["decks"][0], seats[1]["decks"][0], seats[2]["decks"][0]]
    cache: dict[str, Any] = {}
    local_batch.prepare_playbooks(tmp_path, spec, decks, ensure, cache=cache)

    assert calls == ["d1"]  # Only the drawn deck, once, though two Playbook seats play it.
    seat = spec["seats"][0]
    assert seat["playbookFolders"] == ["/books/d1"]
    assert seat["playbookVariant"]["note"] is None
    assert local_batch.playbook_selection(seat, "d1") == {"requested": True, "used": True}
    assert local_batch.playbook_selection(spec["seats"][1], "d1") is None
    assert spec["seats"][2]["playbookFolders"] == ["/books/d1"]
    assert "DEEPDECK_PLAYBOOK_PROGRESS" in capsys.readouterr().out
    assert local_batch.runner_key(seat) == "a#playbook" and local_batch.runner_key(spec["seats"][1]) == "a"

    # A later game that draws a failing deck compiles only that one and keeps the first.
    local_batch.prepare_playbooks(tmp_path, spec, [seats[0]["decks"][1], *decks[1:]], ensure, cache=cache)
    assert calls == ["d1", "d2"]
    assert seat["playbookFolders"] == ["/books/d1"]
    assert "D2" in seat["playbookVariant"]["note"]
    assert local_batch.playbook_selection(seat, "d2")["used"] is False


@pytest.mark.asyncio
async def test_random_against_random_prepares_only_the_two_drawn_playbooks(tmp_path, monkeypatch) -> None:
    """A random deck is drawn before any playbook is prepared: a 130-deck pool must not compile
    130 playbooks before a single game."""
    directory = tmp_path / ".deepdeck" / "batches" / "abcdef0123456789"
    directory.mkdir(parents=True)
    pool = tuple(f"d{index}" for index in range(30))
    spec = {"id": directory.name, "seed": 7, "firstSeed": 7, "format": "legacy", "games": 1,
            "selectionVersion": "per-match/v1",
            "seats": [{**_seat("a", playbook="v2", decks=pool), "randomDeck": True},
                      {**_seat("b", playbook="v2", decks=pool), "randomDeck": True}]}
    spec_path = directory / "batch-spec.json"
    spec_path.write_text(json.dumps(spec))
    compiled_decks: list[str] = []
    played: list[list[str]] = []

    async def serve():
        await asyncio.Event().wait()

    async def ready(**_kwargs):
        pass

    def runner(*_args, **_kwargs):
        return SimpleNamespace(serve=serve, wait_until_connected=ready)

    async def one_game(_client, _root, _batch, index, match_spec, _runners, _rng, _recorder, *, decks):
        played.append([str(deck["id"]) for deck in decks])
        assert {d for seat in match_spec["seats"] for d in seat["playbookVariant"]["decks"]} == set(played[-1])
        return {"replayId": f"r-{index}"}

    def ensure(_root, deck_id, *_args, **_kwargs):
        compiled_decks.append(deck_id)
        return {"folder": str(tmp_path / "books" / deck_id), "compiled": True}

    monkeypatch.setattr(local_batch, "_runner", runner)
    monkeypatch.setattr(local_batch, "_one_game", one_game)
    monkeypatch.setattr(deck_playbooks, "ensure_deck_playbook", ensure)
    await local_batch.run(argparse.Namespace(root=tmp_path, spec=spec_path, engine_url="http://127.0.0.1:8787"))

    assert len(played) == 1 and len(compiled_decks) <= 2
    assert sorted(compiled_decks) == sorted(set(played[0]))
    # The same draw as before this change: the seed alone decides the decks.
    import random

    from deepdeck_learner.play_settings import game_seed
    rng = random.Random(game_seed(spec, 1))
    assert played[0] == [str(d["id"]) for d in local_batch._selected_decks(spec, rng)]


@pytest.mark.asyncio
async def test_a_later_game_loads_the_playbook_of_its_new_deck_into_the_same_runner(tmp_path, monkeypatch) -> None:
    directory = tmp_path / ".deepdeck" / "batches" / "abcdef0123456789"
    directory.mkdir(parents=True)
    spec = {"id": directory.name, "seed": 1, "firstSeed": 1, "format": "legacy", "games": 2,
            "seats": [{**_seat("a", playbook=True, decks=("d1", "d2")), "randomDeck": True}, _seat("b")]}
    spec_path = directory / "batch-spec.json"
    spec_path.write_text(json.dumps(spec))
    draws = iter([["d1", "d1"], ["d2", "d1"]])
    created: list[str] = []
    reloaded: list[list[Path]] = []
    pilot = object()

    async def serve():
        await asyncio.Event().wait()

    async def ready(**_kwargs):
        pass

    def runner(path, *_args, on_agent=None, **_kwargs):
        created.append(str(path))
        if on_agent:
            on_agent(pilot)
        return SimpleNamespace(serve=serve, wait_until_connected=ready)

    async def one_game(_client, _root, _batch, index, _spec, _runners, _rng, _recorder, **_kw):
        return {"replayId": f"r-{index}"}

    def attach(agent, _policy, _directory, shared):
        assert agent is pilot
        reloaded.append(shared)

    monkeypatch.setattr(local_batch, "_runner", runner)
    monkeypatch.setattr(local_batch, "_one_game", one_game)
    monkeypatch.setattr(local_batch, "attach_playbook", attach)
    monkeypatch.setattr(local_batch, "_selected_decks", lambda match_spec, _rng: [
        {"id": d, "name": d, "cards": []} for d in next(draws)])
    monkeypatch.setattr(deck_playbooks, "ensure_deck_playbook",
                        lambda _root, deck_id, *_a, **_k: {"folder": f"/books/{deck_id}", "compiled": True})
    await local_batch.run(argparse.Namespace(root=tmp_path, spec=spec_path, engine_url="http://127.0.0.1:8787"))

    assert created == ["a", "b"]  # One runner per seat for both games.
    assert reloaded == [[Path("/books/d1"), Path("/books/d2")]]


@pytest.mark.asyncio
async def test_a_mirror_seats_the_pilot_and_its_playbook_variant_as_two_runners(tmp_path, monkeypatch) -> None:
    directory = tmp_path / ".deepdeck" / "batches" / "abcdef0123456789"
    directory.mkdir(parents=True)
    spec = {"id": directory.name, "seed": 1, "firstSeed": 1, "format": "legacy", "games": 1,
            "seats": [_seat("a"), _seat("a", playbook=True)]}
    spec_path = directory / "batch-spec.json"
    spec_path.write_text(json.dumps(spec))
    connected: list[tuple[str, Any, str]] = []

    async def serve():
        await asyncio.Event().wait()

    async def ready(**_kwargs):
        pass

    def runner(path, *_args, namespace="", shared_playbooks=None, **_kwargs):
        connected.append((str(path), shared_playbooks, namespace))
        return SimpleNamespace(serve=serve, wait_until_connected=ready)

    async def one_game(_client, _root, _batch, index, match_spec, runners, _rng, _recorder, **_kw):
        assert set(runners) == {"a", "a#playbook"}
        assert match_spec["seats"][1]["playbookVariant"]["decks"]["d1"]["ok"]
        return {"replayId": f"r-{index}"}

    monkeypatch.setattr(local_batch, "_runner", runner)
    monkeypatch.setattr(local_batch, "_one_game", one_game)
    monkeypatch.setattr(deck_playbooks, "ensure_deck_playbook",
                        lambda *_args, **_kwargs: {"folder": str(tmp_path / "books"), "compiled": False})
    await local_batch.run(argparse.Namespace(root=tmp_path, spec=spec_path, engine_url="http://127.0.0.1:8787"))

    assert connected == [("a", None, directory.name),
                         ("a", [tmp_path / "books"], f"{directory.name}.playbook")]


@pytest.mark.asyncio
async def test_a_mirror_seats_both_playbook_variants_as_two_runners(tmp_path, monkeypatch) -> None:
    directory = tmp_path / ".deepdeck" / "batches" / "abcdef0123456789"
    directory.mkdir(parents=True)
    spec = {"id": directory.name, "seed": 1, "firstSeed": 1, "format": "legacy", "games": 1,
            "seats": [_seat("a", playbook=True), _seat("a", playbook="v2")]}
    spec_path = directory / "batch-spec.json"
    spec_path.write_text(json.dumps(spec))
    connected: list[tuple[Any, str, bool]] = []

    async def serve():
        await asyncio.Event().wait()

    async def ready(**_kwargs):
        pass

    def runner(_path, *_args, namespace="", shared_playbooks=None, cast_equity=False, **_kwargs):
        connected.append((shared_playbooks, namespace, cast_equity))
        return SimpleNamespace(serve=serve, wait_until_connected=ready)

    async def one_game(_client, _root, _batch, index, match_spec, runners, _rng, _recorder, **_kw):
        assert set(runners) == {"a#playbook", "a#playbook-v2"}
        return {"replayId": f"r-{index}"}

    monkeypatch.setattr(local_batch, "_runner", runner)
    monkeypatch.setattr(local_batch, "_one_game", one_game)
    monkeypatch.setattr(deck_playbooks, "ensure_deck_playbook",
                        lambda *_args, **_kwargs: {"folder": str(tmp_path / "books"), "compiled": False})
    await local_batch.run(argparse.Namespace(root=tmp_path, spec=spec_path, engine_url="http://127.0.0.1:8787"))

    # Both reuse the deck's shared playbook; only v2 scores casts, under its own namespace.
    assert connected == [([tmp_path / "books"], f"{directory.name}.playbook", False),
                         ([tmp_path / "books"], f"{directory.name}.playbook-v2", True)]
    assert [local_batch.seat_variant(seat) for seat in spec["seats"]] == ["playbook", "playbook-v2"]


def test_the_batch_spec_names_the_playbook_variant(tmp_path, monkeypatch) -> None:
    _deck(tmp_path)
    policy = create_agent(tmp_path, {"name": "Tempo Pilot", "format": "legacy", "deckVersionIds": ["deck-v1"]})
    manager = JobManager(tmp_path)
    monkeypatch.setattr(manager, "_refresh_playtest_deck_rules", lambda _, __, cards: cards)
    request = {"format": "legacy", "games": 2, "seed": 3, "seats": [
        {"kind": "agent", "agent_id": policy["id"], "deck_id": "deck-v1"},
        {"kind": "agent", "agent_id": policy["id"], "deck_id": "deck-v1", "playbook": True}]}

    _, _, artifact = manager._batch_command(request)  # noqa: SLF001
    seats = json.loads((artifact / "batch-spec.json").read_text())["seats"]

    assert [seat["name"] for seat in seats] == ["Tempo Pilot", "Tempo Pilot · Playbook"]
    assert "playbook" not in seats[0] and seats[1]["playbook"] is True
    assert request["_job_details"]["seats"][1]["playbook"] is True

    request = {"format": "legacy", "games": 2, "seed": 3, "seats": [
        {"kind": "agent", "agent_id": policy["id"], "deck_id": "deck-v1", "playbook": True},
        {"kind": "agent", "agent_id": policy["id"], "deck_id": "deck-v1", "playbook": "v2"}]}
    _, _, artifact = manager._batch_command(request)  # noqa: SLF001
    seats = json.loads((artifact / "batch-spec.json").read_text())["seats"]

    assert [seat["name"] for seat in seats] == ["Tempo Pilot · Playbook", "Tempo Pilot · Playbook v2"]
    assert [seat["playbook"] for seat in seats] == [True, "v2"]
    assert [seat["playbook"] for seat in request["_job_details"]["seats"]] == [True, "v2"]


def test_commander_decks_check_and_compile_as_commander_without_matchups(tmp_path, monkeypatch) -> None:
    from deepdeck_learner import playbooks

    _deck(tmp_path)
    path = tmp_path / ".deepdeck" / "decks" / "deck-v1.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "format": "commander"}))
    formats: list[str] = []
    compiled_pairs: list[tuple[str, str | None]] = []

    def compiled_deck(_manager, deck_id, game_format, _url):
        formats.append(game_format)
        return deck_id, _cards()

    class Compiler:
        def __init__(self, *_args, **_kwargs) -> None: ...

        def compile(self, deck_id, opponent, _path):
            compiled_pairs.append((deck_id, opponent))

    monkeypatch.setattr(playbooks, "_compiled_deck", compiled_deck)
    monkeypatch.setattr(playbooks, "PlaybookCompiler", Compiler)
    manager = JobManager(tmp_path)

    playbooks.check_shared_playbook(manager, "deck-v1", {}, "http://127.0.0.1:8787")
    assert formats == ["commander"]  # the deck's own format when the request names none

    policy = create_agent(tmp_path, {"name": "Commander Pilot", "format": "commander", "deckVersionIds": ["deck-v1"]})
    playbooks.compile_agent_playbooks(manager, policy["id"], {"opponents": ["other-deck"]}, "http://127.0.0.1:8787")
    assert formats[1:] == ["commander"] and compiled_pairs == [("deck-v1", None)]
