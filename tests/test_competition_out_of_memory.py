"""A match that runs out of memory keeps its error; the rest of the event goes on without it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_local_competitions import FakeManager, event, service

from deepdeck_learner import competitions
from deepdeck_learner.competitions import OUT_OF_MEMORY, CompetitionService, out_of_memory

Event = dict[str, Any]


@pytest.fixture(autouse=True)
def one_match_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(competitions, "admits_another_match", lambda: True)


def failing(manager: FakeManager, log: str = "MemoryError") -> None:
    manager.jobs[str(len(manager.requests))].update(status="failed", exit_code=1, logs=["Traceback", log])


def playing_all(store: CompetitionService, manager: FakeManager, c: Event) -> None:
    """Every match that can be played is won by its first seat."""
    for _ in range(40):
        store.tick(c)
        if c["status"] != "running":
            return
        manager.jobs[str(len(manager.requests))].update(
            status="completed", details={"completed": 1, "winner": "batch-seat-1"}
        )
    raise AssertionError("the event never stopped")


def starved(tmp_path: Path, kind: str, n: int, log: str = "MemoryError", **extra: Any) -> tuple[Any, Any, Event, Event]:
    """An event whose first match has just run out of memory."""
    store, manager = service(tmp_path)
    c = event(kind, n, parallel_matches=1, **extra)
    store._save(c)
    store.tick(c)
    first = next(m for m in c["matches"] if m["status"] == "playing")
    failing(manager, log)
    store.tick(c)
    return store, manager, c, first


@pytest.mark.parametrize(
    "log", ["MemoryError", "RuntimeError: can't start new thread", "memory allocation of 4096 bytes failed"]
)
def test_the_other_matches_go_on_and_the_round_waits_for_a_decision(tmp_path: Path, log: str) -> None:
    store, manager, c, first = starved(tmp_path, "swiss", 6, log, rounds=2)
    assert first["status"] == "error" and out_of_memory(first)
    assert first["attempts"][-1]["error"].startswith(OUT_OF_MEMORY) and log in first["attempts"][-1]["error"]
    assert c["status"] == "running" and c["error"] is None and len(manager.requests) == 2  # the next one started
    playing_all(store, manager, c)
    assert c["status"] == "paused" and {m["round"] for m in c["matches"]} == {1}
    names = {p["id"]: p["name"] for p in c["entrants"]}
    assert " vs ".join(names[p] for p in first["players"]) in c["error"]
    assert first["status"] == "error" and first["winner"] is None  # no result was made up


def test_resuming_does_not_play_it_again(tmp_path: Path) -> None:
    store, manager, c, first = starved(tmp_path, "swiss", 4, rounds=2)
    playing_all(store, manager, c)
    played = len(manager.requests)
    resumed = store.control(c["id"], "resume")
    assert resumed["status"] == "running"
    store.tick(resumed)
    assert resumed["status"] == "paused" and "ran out of memory" in resumed["error"]
    assert len(manager.requests) == played


def test_resuming_leaves_a_match_an_earlier_version_recorded(tmp_path: Path) -> None:
    store, manager, c, first = starved(tmp_path, "swiss", 4, rounds=2)
    first["attempts"][-1]["error"] = "RuntimeError: can't start new thread"
    c.update(status="paused", error="RuntimeError: can't start new thread")
    store._save(c)
    resumed = store.control(c["id"], "resume")
    assert [m["status"] for m in resumed["matches"] if m["id"] == first["id"]] == ["error"]


def test_the_organizer_retries_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, manager, c, first = starved(tmp_path, "swiss", 4, rounds=2)
    monkeypatch.setattr(store, "_start", lambda: None)
    playing_all(store, manager, c)
    c = store.retry_match(c["id"], first["id"])
    assert c["error"] is None
    c = store.control(c["id"], "resume")
    playing_all(store, manager, c)
    assert c["status"] == "completed" and all(m["status"] == "done" for m in c["matches"])


@pytest.mark.parametrize("way", ["no result", "disqualify"])
def test_the_organizer_settles_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str) -> None:
    store, manager, c, first = starved(tmp_path, "swiss", 4, rounds=2)
    monkeypatch.setattr(store, "_start", lambda: None)
    playing_all(store, manager, c)
    if way == "disqualify":
        c = store.disqualify(c["id"], first["players"][0])
    else:
        c = store.end_match(c["id"], first["id"], None)
    assert c["error"] is None
    c = store.control(c["id"], "resume")
    playing_all(store, manager, c)
    assert c["status"] == "completed"


def test_a_playoff_waits_for_who_advances(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, manager, c, first = starved(tmp_path, "single", 4)
    monkeypatch.setattr(store, "_start", lambda: None)
    playing_all(store, manager, c)
    assert c["status"] == "paused" and "advances" in c["error"] and c["champion"] is None
    assert sum(m["status"] == "done" for m in c["matches"]) == 1  # the other semifinal
    c = store.end_match(c["id"], first["id"], first["players"][1])
    c = store.control(c["id"], "resume")
    playing_all(store, manager, c)
    assert c["status"] == "completed" and c["champion"]


def test_a_restart_keeps_it_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, manager, c, first = starved(tmp_path, "swiss", 4, rounds=2)
    store._save(c)
    restarted = CompetitionService(tmp_path, manager)
    monkeypatch.setattr(restarted, "_start", lambda: None)
    c = restarted.control(c["id"], "resume")
    playing_all(restarted, manager, c)
    assert c["status"] == "paused" and "ran out of memory" in c["error"]
    assert next(m for m in c["matches"] if m["id"] == first["id"])["status"] == "error"


def test_any_other_error_still_pauses_the_event(tmp_path: Path) -> None:
    _, manager, c, first = starved(tmp_path, "swiss", 6, "Engine failed", rounds=2)
    assert c["status"] == "paused" and c["error"] == "Engine failed" and len(manager.requests) == 1
    assert not out_of_memory(first)
