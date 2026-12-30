"""Ending a match, disqualifying an entrant, and the running score of a match."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_competition_delete_and_size import SETUPS, event, play, service

from deepdeck_learner.competition_projection import projected_bracket
from deepdeck_learner.competitions import record_result, standings, withdrawn

LEGACY = [setup for setup in SETUPS if setup[2].get("format") != "commander" and setup[1] > 2]


def running(store: Any, manager: Any, c: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Attach a live worker to the first ready match."""
    m = next(m for m in c["matches"] if m["status"] == "ready")
    job = manager.create({"kind": "playtest.batch"})
    m.update(status="playing", jobId=job["id"])
    c.update(activeJobs=[{"jobId": job["id"], "matchId": m["id"]}], status="running")
    store._save(c)
    return m, job["id"]


@pytest.mark.parametrize("kind,n,extra", LEGACY)
@pytest.mark.parametrize("before", [0, 1, 3, 7])
@pytest.mark.parametrize("count", [1, 2, 99])
def test_every_event_finishes_after_disqualifications(
    tmp_path: Path, kind: str, n: int, extra: dict[str, Any], before: int, count: int
) -> None:
    store, _ = service(tmp_path)
    c = event(kind, n, **extra)
    for _ in range(before):
        ready = next((m for m in c["matches"] if m["status"] == "ready"), None)
        if ready is None:
            break
        won = {"winner": "batch-seat-1", "winsByPlayerId": {"batch-seat-1": 2}}
        record_result(c, ready["id"], won)
    store._save(c)
    # The strongest entrants first: they hold the most future matches.
    for player in [f"p{i + 1}" for i in range(min(count, n - 1))]:
        if store.get(c["id"])["status"] == "completed":
            break
        store.disqualify(c["id"], player)
    c = store.get(c["id"])
    projected_bracket(c)
    out = withdrawn(c)
    for m in c["matches"]:
        if m["status"] in {"ready", "playing"}:
            assert not out.intersection(m["players"])
    play(c)
    assert c["status"] == "completed"
    assert c["champion"] and c["champion"] not in out
    table = standings(c)
    assert {r["id"] for r in table[len(table) - len(out):]} == out


def test_disqualifying_a_player_stops_their_match_and_gives_it_to_the_opponent(
    tmp_path: Path,
) -> None:
    store, manager = service(tmp_path)
    c = event("swiss", 4, rounds=2)
    m, job = running(store, manager, c)
    loser, winner = m["players"]
    c = store.disqualify(c["id"], loser)
    ended = next(x for x in c["matches"] if x["id"] == m["id"])
    assert (ended["status"], ended["winner"], ended["score"]) == ("done", winner, None)
    assert ended["forfeit"] and ended["attempts"][-1]["jobId"] == job
    assert manager.terminated == [job] and c["activeJobs"] == []
    rows = {r["id"]: r for r in c["standings"]}
    assert rows[winner]["points"] == 3 and rows[winner]["gameWins"] == 0
    assert rows[loser]["rank"] == 4
    with pytest.raises(ValueError, match="already disqualified"):
        store.disqualify(c["id"], loser)
    with pytest.raises(KeyError):
        store.disqualify(c["id"], "nobody")


def test_a_match_can_end_without_a_result_except_in_playoffs(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("round_robin", 4)
    m, job = running(store, manager, c)
    c = store.end_match(c["id"], m["id"], None)
    ended = next(x for x in c["matches"] if x["id"] == m["id"])
    assert ended["cancelled"] and ended["winner"] is None and manager.terminated == [job]
    assert all(r["played"] == 0 and r["draws"] == 0 for r in c["standings"])
    with pytest.raises(ValueError, match="waiting or being played"):
        store.end_match(c["id"], m["id"], None)

    bracket = event("single", 4)
    m, _ = running(store, manager, bracket)
    with pytest.raises(ValueError, match="needs a winner"):
        store.end_match(bracket["id"], m["id"], None)
    with pytest.raises(ValueError, match="player of this match"):
        store.end_match(bracket["id"], m["id"], "p99")
    ended = store.end_match(bracket["id"], m["id"], m["players"][1])
    assert next(x for x in ended["matches"] if x["id"] == m["id"])["winner"] == m["players"][1]


def test_ending_the_failed_match_clears_the_error_of_a_paused_event(tmp_path: Path) -> None:
    store, _ = service(tmp_path)
    c = event("round_robin", 4)
    c["matches"][0]["status"] = "error"
    c.update(status="paused", error="Worker exceeded the match safety limit.")
    store._save(c)
    c = store.end_match(c["id"], c["matches"][0]["id"], c["matches"][0]["players"][0])
    assert c["error"] is None and c["status"] == "paused"


def failed_match(store: Any, manager: Any, c: dict[str, Any]) -> dict[str, Any]:
    """The running match fails, as it does at its time limit."""
    m, job = running(store, manager, c)
    manager.jobs[job].update(status="failed", logs=["The table reached its limit."])
    store.tick(c)
    return m


@pytest.mark.parametrize("decision", ["end", "disqualify"])
def test_the_event_goes_on_once_its_failed_match_is_settled(tmp_path: Path, decision: str) -> None:
    store, manager = service(tmp_path)
    c = event("single", 8, parallel_matches=1)
    m = failed_match(store, manager, c)
    assert store.get(c["id"])["status"] == "paused"
    if decision == "end":
        after = store.end_match(c["id"], m["id"], m["players"][0])
    else:
        after = store.disqualify(c["id"], m["players"][1])
    assert (after["status"], after["error"]) == ("running", None)
    store.tick(after)
    assert [x["status"] for x in after["matches"][:2]] == ["done", "playing"]


def test_a_second_failed_match_keeps_the_event_paused(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 8, parallel_matches=2)
    c["status"] = "running"
    store._save(c)
    store.tick(c)
    first, second = [m for m in c["matches"] if m["status"] == "playing"]
    for m in (first, second):
        manager.jobs[m["jobId"]].update(status="failed", logs=["The table reached its limit."])
        store.tick(c)
    after = store.end_match(c["id"], first["id"], first["players"][0])
    assert after["status"] == "paused" and after["error"]
    assert store.end_match(c["id"], second["id"], second["players"][0])["status"] == "running"


def test_a_pause_the_organizer_asked_for_stays_after_a_failure(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 8, parallel_matches=1)
    m, job = running(store, manager, c)
    c = store.control(c["id"], "pause")
    manager.jobs[job].update(status="failed", logs=["The table reached its limit."])
    store.tick(c)
    assert store.end_match(c["id"], m["id"], m["players"][0])["status"] == "paused"


def test_commander_and_finished_events_refuse_a_disqualification(tmp_path: Path) -> None:
    store, _ = service(tmp_path)
    commander = event("single", 4, format="commander")
    store._save(commander)
    with pytest.raises(ValueError, match="four players"):
        store.disqualify(commander["id"], "p1")
    done = event("single", 2)
    play(done)
    store._save(done)
    with pytest.raises(ValueError, match="is over"):
        store.disqualify(done["id"], "p1")


def test_a_running_match_shows_its_score_and_never_saves_it(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("round_robin", 4)
    m, job = running(store, manager, c)
    manager.jobs[job]["details"] = {
        "liveScore": {"wins": {"batch-seat-1": 1, "batch-seat-2": 0}, "gameNumber": 2}
    }
    read = store.get(c["id"])
    match = next(x for x in read["matches"] if x["id"] == m["id"])
    assert match["liveScore"] == {"wins": [1, 0], "gameNumber": 2}
    store._save(read)
    assert "liveScore" not in str(store._raw(c["id"]))


def test_routes(tmp_path: Path, monkeypatch: Any) -> None:
    from fastapi.testclient import TestClient

    from deepdeck_learner.app import create_app
    from deepdeck_learner.competitions import CompetitionService

    monkeypatch.setattr(CompetitionService, "_start", lambda self: None)
    client = TestClient(create_app(tmp_path))
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    store = CompetitionService(tmp_path, None)
    c = event("round_robin", 4)
    c["status"] = "paused"
    store._save(c)
    base = f"/api/v1/local-competitions/{c['id']}"
    match = c["matches"][0]
    end = f"{base}/matches/{match['id']}/end"
    assert client.post(end, json={"winner": None}).status_code == 403
    assert client.post(end, json={}, headers=headers).status_code == 422
    assert client.post(end, json={"winner": None}, headers=headers).status_code == 200
    assert client.post(end, json={"winner": None}, headers=headers).status_code == 422
    out = client.post(f"{base}/entrants/p1/disqualify", headers=headers)
    assert out.status_code == 200 and out.json()["entrants"][0]["disqualified"] is True
    assert client.post(f"{base}/entrants/p99/disqualify", headers=headers).status_code == 404
