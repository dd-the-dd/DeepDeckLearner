"""Deleting a local competition, and its size shown before it starts."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil
import pytest

from deepdeck_learner import competitions
from deepdeck_learner.competitions import (
    CompetitionInUse,
    CompetitionService,
    competition_size,
    create_competition,
    record_result,
)


def entrants(n: int) -> list[dict[str, Any]]:
    return [{"agent_id": f"agent-{i}", "name": f"Player {i}"} for i in range(n)]


def event(kind: str, n: int, **extra: Any) -> dict[str, Any]:
    payload = {"type": kind, "seed": 0, "seeding": "registration", "entrants": entrants(n)}
    return create_competition({**payload, **extra})


def play(c: dict[str, Any], *, upset_final: bool = False) -> int:
    """Matches the real scheduler plays when the first seat wins (or upsets)."""
    played = 0
    while c["status"] != "completed":
        m = next(m for m in c["matches"] if m["status"] == "ready")
        seat = 2 if upset_final and m["stage"] == "final" else 1
        record_result(
            c,
            m["id"],
            {
                "winner": f"batch-seat-{seat}",
                "winsByPlayerId": {f"batch-seat-{seat}": 2},
            },
        )
        played += 1
        assert played < 5000
    return played


SETUPS: list[tuple[str, int, dict[str, Any]]] = [
    ("single", 2, {}),
    ("single", 13, {}),
    ("single", 13, {"playoff_wins": 2}),
    ("double", 7, {}),
    ("double", 12, {"playoff_wins": 2}),
    ("round_robin", 5, {"legs": 2}),
    ("round_robin", 13, {"legs": 1}),
    ("round_robin_cut", 13, {"legs": 1, "cut": 8}),
    ("round_robin_cut", 6, {"legs": 2, "cut": 3, "reseed": True}),
    ("groups_cut", 10, {"groups": 3, "qualifiers_per_group": 2}),
    ("swiss", 9, {"rounds": 4}),
    ("swiss", 10, {}),
    ("swiss_cut", 9, {"rounds": 3, "cut": 4}),
    ("swiss_cut", 10, {"cut": 3, "playoff_wins": 2}),
    ("random_season", 7, {"rounds": 3}),
    ("random_season_cut", 9, {"rounds": 2, "cut": 5}),
    ("random_season_cut", 8, {"format": "commander", "cut": 4}),
    ("single", 16, {"format": "commander"}),
    ("groups_cut", 8, {"format": "commander", "qualifiers_per_group": 2}),
]


@pytest.mark.parametrize("kind,n,extra", SETUPS)
def test_size_matches_the_scheduler(kind: str, n: int, extra: dict[str, Any]) -> None:
    size = competition_size({"type": kind, "entrants": entrants(n), **extra})
    assert play(event(kind, n, **extra)) == size["matches"]["min"]
    if kind == "double":
        assert play(event(kind, n, **extra), upset_final=True) <= size["matches"]["max"]
    else:
        wins = extra.get("playoff_wins", 1)
        assert size["matches"]["max"] >= size["matches"]["min"]
        if wins == 1:
            assert size["matches"]["max"] == size["matches"]["min"]
    games = size["gamesPerMatch"]
    assert size["games"] == {
        "min": size["matches"]["min"] * games["min"],
        "max": size["matches"]["max"] * games["max"],
    }


@pytest.mark.parametrize("n,losses", [(2, 1), (5, 2), (8, 3)])
def test_size_bounds_n_loss_events(n: int, losses: int) -> None:
    size = competition_size({"type": "loss_limit", "losses": losses, "entrants": entrants(n)})
    assert size["matches"] == {"min": (n - 1) * losses, "max": n * losses - 1}
    assert size["matches"]["min"] <= play(event("loss_limit", n, losses=losses))
    assert play(event("loss_limit", n, losses=losses)) <= size["matches"]["max"]


def test_size_of_the_reported_competition() -> None:
    # 13 entrants, 5 legs, cut 8: 390 round-robin matches, 65 byes and 7 playoffs.
    size = competition_size(
        {"type": "round_robin_cut", "legs": 5, "cut": 8, "entrants": entrants(13)}
    )
    assert size["matches"] == {"min": 397, "max": 397}
    assert size["byes"] == 65
    assert size["games"] == {"min": 794, "max": 1191}
    one_leg = competition_size({"type": "round_robin_cut", "cut": 8, "entrants": entrants(13)})
    assert one_leg["matches"]["min"] == 78 + 7


def test_size_rejects_what_creation_rejects() -> None:
    with pytest.raises(ValueError):
        competition_size({"type": "round_robin", "legs": 0, "entrants": entrants(4)})
    with pytest.raises(ValueError):
        competition_size({"type": "single", "format": "commander", "entrants": entrants(5)})


class FakeManager:
    def __init__(self) -> None:
        self.jobs: dict[str, Any] = {}
        self.requests: list[dict[str, Any]] = []
        self.terminated: list[str] = []
        self.discarded: list[str] = []

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(payload)
        key = str(len(self.requests))
        self.jobs[key] = {"id": key, "kind": payload["kind"], "status": "running", "details": {}}
        return self.jobs[key]

    def get(self, key: str) -> dict[str, Any] | None:
        return self.jobs.get(key)

    def stop(self, key: str) -> dict[str, Any]:
        self.jobs[key]["status"] = "stopped"
        return self.jobs[key]

    def terminate(self, key: str) -> bool:
        self.terminated.append(key)
        self.stop(key)
        return True

    def discard_jobs(self, keys: list[str]) -> int:
        self.discarded.extend(keys)
        return len(keys)


def service(tmp_path: Path) -> tuple[CompetitionService, FakeManager]:
    (tmp_path / ".deepdeck").mkdir(exist_ok=True)
    manager = FakeManager()
    store = CompetitionService(tmp_path, manager)
    store._start = lambda: None  # type: ignore[method-assign]
    return store, manager


def test_delete_completed_competition(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    store._save(c)
    store.tick(c)
    manager.jobs["1"].update(status="completed", details={"completed": 1, "winner": "batch-seat-1"})
    store.tick(c)
    assert c["status"] == "completed"

    result = store.delete(c["id"])
    assert result["deleted"] is True
    assert result["stoppedJobs"] == 0
    assert set(result["kept"]) >= {"replays", "statistics"}
    assert manager.terminated == []
    assert manager.discarded == ["1"]
    with pytest.raises(KeyError):
        store.get(c["id"])
    assert store.list() == []


def test_delete_paused_competition(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("round_robin", 3)
    c["status"] = "paused"
    store._save(c)
    store.delete(c["id"])
    assert store.list() == []
    with pytest.raises(KeyError):
        store.delete(c["id"])


def test_delete_running_competition_stops_its_workers(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 8)
    store, manager = service(tmp_path)
    c = event("round_robin", 4, parallel_matches=2)
    store._save(c)
    store.tick(c)
    assert [job["status"] for job in manager.jobs.values()] == ["running", "running"]

    result = store.delete(c["id"])
    assert sorted(manager.terminated) == ["1", "2"]
    assert all(job["status"] == "stopped" for job in manager.jobs.values())
    assert sorted(manager.discarded) == ["1", "2"]
    assert result["stoppedJobs"] == 2
    assert store.list() == []
    # The scheduler finds nothing left to run or save for it.
    store._run()
    assert store.list() == []
    assert len(manager.requests) == 2


def test_delete_keeps_the_event_when_a_worker_survives(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    store._save(c)
    store.tick(c)
    manager.terminate = lambda key: False  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        store.delete(c["id"])
    kept = store.get(c["id"])
    assert kept["status"] == "paused"
    assert "could not be terminated" in kept["error"]


def human_event() -> dict[str, Any]:
    return event(
        "single",
        2,
        entrants=[{"kind": "human", "name": "You", "deck_id": "local-deck"}, {"agent_id": "a1"}],
    )


def test_delete_refuses_a_live_human_match_without_force(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = human_event()
    store._save(c)
    store.tick(c)
    assert manager.requests[0]["kind"] == "playtest.table"
    with pytest.raises(CompetitionInUse, match="force"):
        store.delete(c["id"])
    assert store.get(c["id"])["status"] == "running"
    assert manager.terminated == []

    store.delete(c["id"], force=True)
    assert manager.terminated == ["1"]
    assert store.list() == []


def test_delete_waits_for_a_scheduler_pass(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    store._save(c)
    done = threading.Event()
    with store.lock:  # A scheduler iteration in progress.
        worker = threading.Thread(target=lambda: (store.delete(c["id"]), done.set()))
        worker.start()
        assert not done.wait(0.3)
        store.tick(c)
    worker.join(10)
    assert done.is_set()
    assert manager.terminated == ["1"]
    assert store.list() == []


def test_scheduler_survives_a_busy_database(tmp_path: Path) -> None:
    store, _ = service(tmp_path)
    calls = iter([RuntimeError("database is locked"), []])

    def flaky() -> list[dict[str, Any]]:
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return value

    store.list = flaky  # type: ignore[method-assign]
    store._run()  # Retries after the error, then exits with nothing to run.
    assert store.thread is None


def test_restart_during_delete_leaves_a_paused_event(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    c["status"] = "deleting"
    store._save(c)
    restarted = CompetitionService(tmp_path, manager)
    again = restarted.get(c["id"])
    assert again["status"] == "paused"
    assert "Delete it again" in again["error"]


def test_delete_route(tmp_path: Path, monkeypatch: Any) -> None:
    from fastapi.testclient import TestClient

    from deepdeck_learner.app import create_app

    monkeypatch.setattr(CompetitionService, "_start", lambda self: None)
    client = TestClient(create_app(tmp_path))
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    store = CompetitionService(tmp_path, None)
    c = event("round_robin", 3)
    c["status"] = "paused"
    store._save(c)
    path = f"/api/v1/local-competitions/{c['id']}"
    assert client.delete(path).status_code == 403
    response = client.delete(path, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True
    assert client.get(path).status_code == 404
    assert client.delete(path, headers=headers).status_code == 404

    plan = client.post(
        "/api/v1/local-competitions/plan",
        json={"type": "round_robin", "legs": 2, "entrants": entrants(4)},
    )
    assert plan.status_code == 200
    assert plan.json()["matches"]["min"] == 12
    assert plan.json()["duration"]["source"] == "default"
    bad = client.post("/api/v1/local-competitions/plan", json={"type": "nope", "entrants": []})
    assert bad.status_code == 422


def test_plan_uses_recent_match_durations(tmp_path: Path) -> None:
    import json
    import sqlite3

    store, _ = service(tmp_path)
    c = event("single", 2)
    c["status"] = "completed"
    store._save(c)
    with sqlite3.connect(store.path) as db:
        db.execute("CREATE TABLE jobs (id TEXT, created_at TEXT, kind TEXT, payload TEXT)")
        for index, seconds in enumerate((60, 120)):
            job = {
                "id": f"j{index}",
                "status": "completed",
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": f"2026-01-01T00:0{seconds // 60}:00+00:00",
                "details": {"competitionId": c["id"]},
            }
            db.execute(
                "INSERT INTO jobs VALUES (?, ?, 'playtest.batch', ?)",
                (job["id"], f"2026-01-0{index + 1}", json.dumps(job)),
            )
    plan = store.plan({"type": "round_robin", "entrants": entrants(4), "parallel_matches": 2})
    duration = plan["duration"]
    assert duration["source"] == "recent"
    assert duration["secondsPerMatch"] == 90
    assert duration["sampleSize"] == 2
    parallel = plan["parallelMatches"]
    assert duration["minSeconds"] == round(6 * 90 / parallel)
    commander = store.average_match_seconds("commander")
    assert commander is None


def test_terminate_kills_the_whole_worker_tree(tmp_path: Path) -> None:
    from deepdeck_learner.jobs import Job, JobManager

    manager = JobManager(tmp_path)
    sleeper = "import time; time.sleep(120)"
    parent_code = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {sleeper!r}]); time.sleep(120)"
    )
    process = subprocess.Popen([sys.executable, "-c", parent_code])
    job = Job(id="job-1", kind="playtest.batch", label="match", argv=[], status="running")
    job.process = process  # type: ignore[assignment]
    manager._jobs[job.id] = job
    deadline = time.monotonic() + 20
    children: list[psutil.Process] = []
    while not children and time.monotonic() < deadline:
        children = psutil.Process(process.pid).children(recursive=True)
        time.sleep(0.1)
    assert children, "the worker did not start its child"

    assert manager.terminate("job-1", timeout=15)
    process.wait(timeout=5)

    def gone(proc: psutil.Process) -> bool:
        try:
            return not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE
        except psutil.Error:
            return True

    assert all(gone(proc) for proc in children), "a worker child was orphaned"
    assert manager.get("job-1")["status"] == "stopped"  # type: ignore[index]


def test_open_competitions_pair_two_players_for_one_game(tmp_path: Path) -> None:
    store, _ = service(tmp_path)
    plan = store.plan(
        {
            "type": "round_robin",
            "format": "open",
            "entrants": entrants(4),
        }
    )
    assert plan["matches"] == {"min": 6, "max": 6}
    assert plan["games"] == {"min": 6, "max": 6}
