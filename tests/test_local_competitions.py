from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from deepdeck_learner import competitions
from deepdeck_learner.competitions import (
    CompetitionService,
    create_competition,
    record_result,
    standings,
)


def event(kind: str, n: int, **extra: Any) -> dict[str, Any]:
    return create_competition(
        {
            "type": kind,
            "seed": 0,
            "seeding": "registration",
            "entrants": [{"agent_id": f"agent-{i}", "name": f"Player {i}"} for i in range(n)],
            **extra,
        }
    )


def finish(c: dict[str, Any], *, lower_wins: bool = False) -> list[dict[str, Any]]:
    played = []
    while c["status"] != "completed":
        ready = [m for m in c["matches"] if m["status"] == "ready"]
        assert ready, c
        m = ready[0]
        seat = 2 if lower_wins and m["stage"] == "final" else 1
        record_result(
            c,
            m["id"],
            {
                "winner": f"batch-seat-{seat}",
                "replayId": m["id"],
                "winsByPlayerId": {
                    "batch-seat-1": 2 if seat == 1 else 1,
                    "batch-seat-2": 2 if seat == 2 else 1,
                },
            },
        )
        played.append(m)
        assert len(played) <= 2000
    return played


@pytest.mark.parametrize("n", range(2, 34))
def test_single_elimination_byes_and_no_fake_matches(n: int) -> None:
    c = event("single", n)
    matches = finish(c)
    assert len(matches) == n - 1
    assert c["champion"] == "p1"
    losses = Counter(m["loser"] for m in matches)
    assert losses[c["champion"]] == 0
    assert all(value == 1 for value in losses.values())
    assert sum(r["played"] for r in standings(c)) == 2 * (n - 1)


@pytest.mark.parametrize("n", range(2, 34))
@pytest.mark.parametrize("reset", [False, True])
def test_true_double_elimination_and_final_reset(n: int, reset: bool) -> None:
    c = event("double", n)
    matches = finish(c, lower_wins=reset)
    assert len(matches) == 2 * n - 2 + int(reset)
    losses = Counter(m["loser"] for m in matches)
    assert losses[c["champion"]] == int(reset)
    assert all(losses[p["id"]] == 2 for p in c["entrants"] if p["id"] != c["champion"])
    reset_match = next(m for m in c["matches"] if m.get("resetAfter"))
    assert reset_match["status"] == ("done" if reset else "skipped")


@pytest.mark.parametrize("n", [2, 3, 4, 5, 10, 17])
@pytest.mark.parametrize("legs", [1, 2, 3])
def test_round_robin_every_pair_once_each_leg(n: int, legs: int) -> None:
    c = event("round_robin", n, legs=legs)
    matches = finish(c)
    assert len(matches) == n * (n - 1) // 2 * legs
    assert set(Counter(frozenset(m["players"]) for m in matches).values()) == {legs}
    for number in {m["round"] for m in c["matches"]}:
        players = [p for m in c["matches"] if m["round"] == number for p in m["players"] if p]
        assert len(players) == len(set(players)) == n
    assert all(r["byes"] == (legs if n % 2 else 0) for r in standings(c))


@pytest.mark.parametrize("n,cut", [(3, 2), (5, 3), (10, 4), (10, 8), (17, 7)])
def test_round_robin_seeds_playoffs(n: int, cut: int) -> None:
    c = event("round_robin_cut", n, cut=cut)
    played = finish(c)
    assert len(played) == n * (n - 1) // 2 + cut - 1
    assert c["playoffSeeds"] == [r["id"] for r in standings(c, "round_robin")[:cut]]
    first = [m for m in c["matches"] if m["stage"] == "winners" and m["round"] == 1]
    assert set(p for m in first for p in m["players"] if p) == set(c["playoffSeeds"])


@pytest.mark.parametrize("n", [2, 3, 4, 5, 8, 10, 17])
def test_swiss_rounds_byes_and_no_avoidable_repeats(n: int) -> None:
    rounds = min(3, n - 1)
    c = event("swiss", n, rounds=rounds)
    played = finish(c)
    assert len(played) == (n // 2) * rounds
    assert max(m["round"] for m in c["matches"]) == rounds
    assert len({frozenset(m["players"]) for m in played}) == len(played)
    assert all(r["byes"] <= 1 for r in standings(c))


@pytest.mark.parametrize("n,rounds,cut", [(3, 2, 2), (8, 3, 4), (9, 3, 4), (10, 4, 8), (17, 5, 7)])
def test_swiss_then_playoffs_seeds_the_bracket_from_the_swiss_standings(
    n: int, rounds: int, cut: int
) -> None:
    c = event("swiss_cut", n, rounds=rounds, cut=cut)
    assert {m["stage"] for m in c["matches"]} == {"swiss"}
    played = finish(c)
    swiss = [m for m in played if m["stage"] == "swiss"]
    # Swiss: paired by points round by round, one bye at most each, no avoidable rematch.
    assert len(swiss) == (n // 2) * rounds
    assert max(m["round"] for m in c["matches"] if m["stage"] == "swiss") == rounds
    assert len({frozenset(m["players"]) for m in swiss}) == len(swiss)
    assert all(r["byes"] <= 1 for r in standings(c, "swiss"))
    # Top cut: the best `cut` of the Swiss standings, seeded in that order.
    assert c["playoffSeeds"] == [r["id"] for r in standings(c, "swiss")[:cut]]
    first = [m for m in c["matches"] if m["stage"] == "winners" and m["round"] == 1]
    assert {p for m in first for p in m["players"] if p} == set(c["playoffSeeds"])
    assert len(played) == len(swiss) + cut - 1
    assert c["status"] == "completed" and c["champion"] in c["playoffSeeds"]


def test_swiss_then_playoffs_breaks_ties_with_the_chosen_tiebreakers() -> None:
    for official in (False, True):
        c = event("swiss_cut", 8, rounds=2, cut=4, official_tiebreakers=official)
        finish(c)
        rows = standings(c, "swiss")
        assert c["parameters"]["officialTiebreakers"] is official
        # Ranked by points, then the tiebreakers, never by registration among equal records.
        assert [r["points"] for r in rows] == sorted((r["points"] for r in rows), reverse=True)
        assert c["playoffSeeds"] == [r["id"] for r in rows[:4]]
        assert [r["rank"] for r in rows] == list(range(1, 9))


def test_swiss_draws_count_but_a_playoff_draw_is_retried() -> None:
    c = event("swiss_cut", 4, rounds=1, cut=2)
    first = next(m for m in c["matches"] if m["status"] == "ready")
    record_result(
        c, first["id"], {"winner": None, "winsByPlayerId": {"batch-seat-1": 1, "batch-seat-2": 1}}
    )
    assert first["status"] == "done" and first["winner"] is None
    finish(c)
    final = next(m for m in c["matches"] if m["stage"] == "winners")
    assert final["winner"] in c["playoffSeeds"]


def test_swiss_then_playoffs_is_legacy_only_and_checks_its_parameters() -> None:
    with pytest.raises(ValueError, match="Commander"):
        event("swiss_cut", 8, format="commander")
    with pytest.raises(ValueError, match="Playoff qualifiers"):
        event("swiss_cut", 6, cut=7)
    with pytest.raises(ValueError, match="Swiss rounds"):
        event("swiss_cut", 6, rounds=7)


@pytest.mark.parametrize("n", [2, 3, 5, 10])
@pytest.mark.parametrize("losses", [1, 2, 3, 5])
def test_loss_limit_exactly_eliminates_at_threshold(n: int, losses: int) -> None:
    c = event("loss_limit", n, losses=losses)
    played = finish(c)
    actual = Counter(m["loser"] for m in played)
    assert actual[c["champion"]] < losses
    assert all(actual[p["id"]] == losses for p in c["entrants"] if p["id"] != c["champion"])


def test_swiss_draw_is_not_a_fake_loss_but_elimination_draw_requires_retry() -> None:
    c = event("swiss", 2, rounds=1)
    record_result(
        c, "m1", {"winner": None, "winsByPlayerId": {"batch-seat-1": 1, "batch-seat-2": 1}}
    )
    assert [r["points"] for r in standings(c)] == [1, 1]
    c = event("single", 2)
    with pytest.raises(ValueError, match="draw"):
        record_result(c, "m1", {"winner": None, "replayId": "draw-replay"})
    assert c["matches"][0]["winner"] is None
    assert c["matches"][0]["attempts"][0]["replayId"] == "draw-replay"


def test_seed_zero_reproduces_field_and_invalid_inputs_fail() -> None:
    payload = {"type": "single", "seed": 0, "entrants": [{"agent_id": str(i)} for i in range(10)]}
    assert create_competition(payload)["entrants"] == create_competition(payload)["entrants"]
    for extra in [
        {"format": "commander"},
        {"type": "unknown"},
        {"entrants": []},
        {"rounds": 0},
        {"engine_url": "https://example.org"},
    ]:
        with pytest.raises(ValueError):
            create_competition({**payload, **extra})


class FakeManager:
    def __init__(self) -> None:
        self.jobs: dict[str, Any] = {}
        self.requests: list[dict[str, Any]] = []

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(payload)
        key = str(len(self.requests))
        self.jobs[key] = {"id": key, "status": "running", "details": {}}
        return self.jobs[key]

    def get(self, key: str) -> dict[str, Any] | None:
        return self.jobs.get(key)

    def stop(self, key: str) -> dict[str, Any]:
        self.jobs[key]["status"] = "stopped"
        return self.jobs[key]


def service(tmp_path: Path) -> tuple[CompetitionService, FakeManager]:
    (tmp_path / ".deepdeck").mkdir(exist_ok=True)
    manager = FakeManager()
    return CompetitionService(tmp_path, manager), manager


def test_real_dispatch_contract_uses_batch_results_and_preserves_failure(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 3)
    store._save(c)
    store.tick(c)
    assert manager.requests[0]["kind"] == "playtest.batch"
    assert manager.requests[0]["games"] == 1
    assert manager.requests[0]["competition_id"] == c["id"]
    first = c["activeMatchId"]
    manager.jobs["1"].update(
        status="completed",
        details={
            "completed": 1,
            "winner": "batch-seat-1",
            "replayId": "replay-1",
            "winsByPlayerId": {"batch-seat-1": 2, "batch-seat-2": 0},
        },
    )
    store.tick(c)
    assert next(m for m in c["matches"] if m["id"] == first)["replayId"] == "replay-1"
    manager.jobs["2"].update(status="failed", logs=["Engine failed"])
    store.tick(c)
    assert c["status"] == "paused"
    assert sum(m["status"] == "done" for m in c["matches"]) == 1
    assert c["champion"] is None
    assert c["activeJobId"] is None
    assert store.get(c["id"])["error"] == "Engine failed"


def test_playbook_entrant_is_stored_named_and_dispatched(tmp_path: Path) -> None:
    c = create_competition(
        {
            "type": "round_robin",
            "seeding": "registration",
            "entrants": [
                {"agent_id": "pilot", "name": "Burn"},
                {"agent_id": "pilot", "name": "Burn", "playbook": True},
            ],
        }
    )
    pilot, variant = c["entrants"]
    assert "playbook" not in pilot and pilot["name"] == "Burn"
    assert variant["playbook"] is True and variant["name"] == "Burn · Playbook"
    assert [row["name"] for row in standings(c)] == ["Burn", "Burn · Playbook"]
    store, manager = service(tmp_path)
    c["status"] = "running"
    store._save(c)
    store.tick(c)
    seats = manager.requests[0]["seats"]
    assert [seat.get("playbook", False) for seat in seats] == [False, True]
    commander = create_competition(
        {
            "type": "random_season",
            "format": "commander",
            "entrants": [{"agent_id": str(i), "playbook": True} for i in range(4)],
        }
    )
    assert all(p["playbook"] is True and p["name"].endswith(" · Playbook") for p in commander["entrants"])


def test_both_playbook_variants_of_one_pilot_enter_as_distinct_entrants(tmp_path: Path) -> None:
    c = create_competition(
        {
            "type": "round_robin",
            "seeding": "registration",
            "entrants": [
                {"agent_id": "pilot", "name": "Burn"},
                # Stored before Playbook v2 existed: `True` still means the Playbook variant.
                {"agent_id": "pilot", "name": "Burn", "playbook": True},
                {"agent_id": "pilot", "name": "Burn", "playbook": "v2"},
                {"agent_id": "pilot", "name": "Burn · Playbook v2", "playbook": "v2"},
                {"agent_id": "pilot", "name": "Odd", "playbook": "v3"},
            ],
        }
    )
    assert [p.get("playbook") for p in c["entrants"]] == [None, True, "v2", "v2", "v3"]
    assert [p["name"] for p in c["entrants"]] == [
        "Burn", "Burn · Playbook", "Burn · Playbook v2", "Burn · Playbook v2", "Odd · Playbook v3"
    ]
    assert len({p["id"] for p in c["entrants"]}) == 5
    store, manager = service(tmp_path)
    c["status"] = "running"
    store._save(c)
    store.tick(c)
    dispatched = [seat.get("playbook", False) for r in manager.requests for seat in r["seats"]]
    assert set(dispatched) <= {False, True, "v2", "v3"} and {True, "v2", "v3"} <= set(dispatched)


def test_restart_does_not_autostart_and_reattaches_existing_job(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    store._save(c)
    store.tick(c)
    restarted = CompetitionService(tmp_path, manager)
    assert restarted.get(c["id"])["status"] == "paused"
    c = restarted.get(c["id"])
    c["status"] = "running"
    restarted.tick(c)
    assert len(manager.requests) == 1
    manager.jobs["1"].update(status="completed", details={"completed": 1, "winner": "batch-seat-2"})
    restarted.tick(c)
    assert c["status"] == "completed"
    assert c["champion"] == "p2"


def test_pause_finishes_match_without_dispatching_next(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("round_robin", 3, parallel_matches=1)
    store._save(c)
    store.tick(c)
    c["status"] = "pausing"
    manager.jobs["1"].update(status="completed", details={"completed": 1, "winner": "batch-seat-1"})
    store.tick(c)
    assert c["status"] == "paused"
    assert len(manager.requests) == 1


def test_ai_events_play_ready_matches_in_parallel(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 8)
    store, manager = service(tmp_path)
    c = event("round_robin", 4, parallel_matches=2)
    store._save(c)

    store.tick(c)
    assert len(manager.requests) == 2
    assert [job["jobId"] for job in c["activeJobs"]] == ["1", "2"]
    assert c["activeJobId"] == "1"
    assert sum(m["status"] == "playing" for m in c["matches"]) == 2

    manager.jobs["2"].update(status="completed", details={"completed": 1, "winner": "batch-seat-1"})
    store.tick(c)
    assert len(manager.requests) == 3
    assert [job["jobId"] for job in c["activeJobs"]] == ["1", "3"]
    assert sum(m["status"] == "done" for m in c["matches"]) == 1


def test_parallel_failure_lets_running_matches_finish_before_pausing(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 8)
    store, manager = service(tmp_path)
    c = event("round_robin", 4, parallel_matches=3)
    store._save(c)
    store.tick(c)

    manager.jobs["1"].update(status="failed", logs=["Engine failed"])
    store.tick(c)
    assert c["status"] == "pausing"
    assert c["error"] == "Engine failed"
    assert len(manager.requests) == 3
    assert sum(m["status"] == "error" for m in c["matches"]) == 1

    for key in ("2", "3"):
        manager.jobs[key].update(
            status="completed", details={"completed": 1, "winner": "batch-seat-1"}
        )
    store.tick(c)
    assert c["status"] == "paused"
    assert c["activeJobs"] == []
    assert sum(m["status"] == "done" for m in c["matches"]) == 2
    assert len(manager.requests) == 3

    resumed = store.control(c["id"], "resume")
    assert resumed["status"] == "running"
    assert sum(m["status"] == "error" for m in resumed["matches"]) == 0


def test_time_per_match_changes_for_the_matches_that_start_after(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("round_robin", 4, parallel_matches=1, match_timeout_seconds=600)
    store._save(c)
    store.tick(c)
    assert manager.requests[0]["match_timeout_seconds"] == 600
    manager.jobs["1"].update(status="failed", logs=["The table reached its safety limit."])
    store.tick(c)
    assert c["status"] == "paused"

    changed = store.set_match_timeout(c["id"], 1_200)
    assert changed["status"] == "paused"
    assert changed["playSettings"]["matchTimeoutSeconds"] == 1_200
    resumed = store.control(c["id"], "resume")
    store.tick(resumed)
    assert manager.requests[1]["match_timeout_seconds"] == 1_200

    for wrong in (5, None, "long"):
        with pytest.raises(ValueError, match="Match safety limit"):
            store.set_match_timeout(c["id"], wrong)
    resumed["status"] = "completed"
    store._save(resumed)
    with pytest.raises(ValueError, match="over"):
        store.set_match_timeout(c["id"], 1_200)


def test_resume_while_other_matches_finish_requeues_the_failed_match(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 8)
    store, manager = service(tmp_path)
    # Resume starts the scheduler thread; the test ticks by hand instead, or both dispatch.
    monkeypatch.setattr(store, "_start", lambda: None)
    c = event("round_robin", 4, parallel_matches=3)
    store._save(c)
    store.tick(c)
    manager.jobs["1"].update(status="failed", logs=["Engine failed"])
    store.tick(c)
    assert c["status"] == "pausing"

    resumed = store.control(c["id"], "resume")
    assert resumed["status"] == "running"
    assert resumed["error"] is None
    assert sum(m["status"] == "error" for m in resumed["matches"]) == 0
    assert len(resumed["activeJobs"]) == 2  # the other matches keep playing

    store.tick(resumed)
    assert len(manager.requests) == 4  # the failed match is dispatched again


def test_parallel_matches_respect_humans_and_the_machine(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 2)
    assert competitions.parallel_match_limit(event("round_robin", 4, parallel_matches=8)) == 2
    assert event("round_robin", 4)["parallelMatches"] == competitions.DEFAULT_PARALLEL_MATCHES
    human = event(
        "round_robin",
        3,
        parallel_matches=4,
        entrants=[
            {"kind": "human", "name": "You", "deck_id": "local-deck"},
            {"agent_id": "a1"},
            {"agent_id": "a2"},
        ],
    )
    assert human["parallelMatches"] == 1
    assert competitions.parallel_match_limit(human) == 1
    # Events saved before parallel dispatch keep playing one match at a time.
    legacy = event("round_robin", 4)
    del legacy["parallelMatches"]
    assert competitions.parallel_match_limit(legacy) == 1
    with pytest.raises(ValueError, match="Parallel matches"):
        event("round_robin", 4, parallel_matches=0)


def test_parent_deadline_pauses_a_worker_that_cannot_yield(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    store._save(c)
    store.tick(c)
    manager.jobs["1"]["started_at"] = "2000-01-01T00:00:00+00:00"
    store.tick(c)
    assert manager.jobs["1"]["status"] == "stopped"
    assert c["status"] == "paused"
    assert c["champion"] is None
    assert c["activeJobId"] is None
    assert "safety limit" in c["error"]


def test_api_history_protected_create_and_resume(tmp_path: Path, monkeypatch: Any) -> None:
    from fastapi.testclient import TestClient

    import deepdeck_learner.agent_studio as studio
    from deepdeck_learner.app import create_app

    monkeypatch.setattr(CompetitionService, "_start", lambda self: None)
    monkeypatch.setattr(
        studio,
        "find_agent",
        lambda root, key: (tmp_path, {"format": "legacy", "deckVersionIds": ["deck"]}),
    )
    client = TestClient(create_app(tmp_path))
    path = "/api/v1/local-competitions"
    payload = {"type": "double", "entrants": [{"agent_id": "a"}, {"agent_id": "b"}]}
    assert client.post(path, json=payload).status_code == 403
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    response = client.post(path, json=payload, headers=headers)
    assert response.status_code == 202
    key = response.json()["id"]
    assert len(client.get(path).json()["items"]) == 1
    assert client.get(f"{path}/{key}").json()["standings"][0]["points"] == 0
    assert client.post(f"{path}/{key}/pause", headers=headers).json()["status"] == "paused"
    assert client.post(f"{path}/{key}/resume", headers=headers).json()["status"] == "running"
    assert client.get(f"{path}/unknown").status_code == 404
    assert (
        client.post(path, json={**payload, "format": "commander"}, headers=headers).status_code
        == 422
    )


def test_resume_recovers_child_created_in_dispatch_crash_window(
    tmp_path: Path, monkeypatch: Any
) -> None:
    store, manager = service(tmp_path)
    c = event("single", 2)
    c["status"] = "paused"
    c["matches"][0].update(status="dispatching", dispatchId="intent-1", seed=0)
    store._save(c)
    with sqlite3.connect(store.path) as db:
        db.execute("CREATE TABLE jobs (id TEXT, payload TEXT)")
        db.execute(
            "INSERT INTO jobs VALUES (?, ?)",
            (
                "existing-child",
                json.dumps(
                    {"id": "existing-child", "details": {"competitionDispatchId": "intent-1"}}
                ),
            ),
        )
    monkeypatch.setattr(store, "_start", lambda: None)
    resumed = store.control(c["id"], "resume")
    assert resumed["activeJobId"] == "existing-child"
    assert resumed["activeMatchId"] == "m1"
    assert resumed["matches"][0]["status"] == "playing"
    assert not manager.requests


def test_standings_break_point_ties_on_game_win_percentage_first() -> None:
    import random

    rng = random.Random(7)
    for _ in range(200):
        c = event("round_robin", 6)
        while c["status"] != "completed" and any(m["status"] == "ready" for m in c["matches"]):
            m = next(m for m in c["matches"] if m["status"] == "ready")
            seat = rng.choice((1, 2))
            loser_games = rng.choice((0, 1))
            record_result(
                c,
                m["id"],
                {
                    "winner": f"batch-seat-{seat}",
                    "replayId": m["id"],
                    "winsByPlayerId": {
                        "batch-seat-1": 2 if seat == 1 else loser_games,
                        "batch-seat-2": 2 if seat == 2 else loser_games,
                    },
                },
            )
        rows = standings(c, "round_robin")
        for above, below in zip(rows, rows[1:], strict=False):
            assert above["points"] >= below["points"]
            if above["points"] == below["points"]:
                assert above["gwp"] >= below["gwp"]


@pytest.mark.parametrize("official", [False, True])
def test_tiebreak_order_between_own_game_and_opponent_match_percentages(official: bool) -> None:
    c = {"parameters": {"officialTiebreakers": official}}
    strong_games = {"points": 3, "omw": 0.4, "ogw": 0.5, "seed": 1}
    strong_opponents = {"points": 3, "omw": 0.6, "ogw": 0.5, "seed": 2}
    ranked = sorted(
        [(strong_games, 0.6), (strong_opponents, 0.5)],
        key=lambda pair: competitions.tiebreak_key(c, pair[0], pair[1]),
    )
    assert ranked[0][0] is (strong_opponents if official else strong_games)


def test_game_win_percentage_is_shown_as_played_without_the_floor() -> None:
    c = event("round_robin", 2)
    m = next(m for m in c["matches"] if m["status"] == "ready")
    record_result(
        c,
        m["id"],
        {
            "winner": "batch-seat-1",
            "replayId": m["id"],
            "winsByPlayerId": {"batch-seat-1": 2, "batch-seat-2": 0},
        },
    )
    rows = {row["gameLosses"]: row for row in standings(c, "round_robin")}
    assert rows[2]["gwp"] == 0.0 and rows[0]["gwp"] == 1.0
    assert rows[0]["ogw"] == 0.0 and rows[0]["omw"] == 0.0


def test_official_tiebreakers_floor_percentages_and_rank_opponents_first() -> None:
    import random

    rng = random.Random(7)
    for official in (False, True):
        c = event("round_robin", 6, official_tiebreakers=official)
        assert c["parameters"]["officialTiebreakers"] is official
        while any(m["status"] == "ready" for m in c["matches"]):
            m = next(m for m in c["matches"] if m["status"] == "ready")
            seat = rng.choice((1, 2))
            record_result(
                c,
                m["id"],
                {
                    "winner": f"batch-seat-{seat}",
                    "replayId": m["id"],
                    "winsByPlayerId": {
                        "batch-seat-1": 2 if seat == 1 else 0,
                        "batch-seat-2": 2 if seat == 2 else 0,
                    },
                },
            )
        rows = standings(c, "round_robin")
        for r in rows:  # the shown game-win % is never floored
            assert r["gwp"] == r["gameWins"] / (r["gameWins"] + r["gameLosses"])
        floor = 0.33 if official else 0.0
        assert all(r["omw"] >= floor and r["ogw"] >= floor for r in rows)
        for above, below in zip(rows, rows[1:], strict=False):
            if above["points"] == below["points"]:
                first = "omw" if official else "gwp"
                assert above[first] >= below[first]
    with pytest.raises(ValueError):
        event("round_robin", 4, official_tiebreakers="yes")


def _agents_with_decks(root: Path) -> None:
    """Two Legacy pilots, each mastering two downloaded decks, as Agent Studio stores them."""
    decks = root / ".deepdeck" / "decks"
    decks.mkdir(parents=True, exist_ok=True)
    for index, (agent_id, deck_ids) in enumerate(
        [
            ("programmatic-aaaaaaaaaaaa", ["deck-a1", "deck-a2"]),
            ("programmatic-bbbbbbbbbbbb", ["deck-b1", "deck-b2"]),
        ]
    ):
        for deck_id in deck_ids:
            (decks / f"{deck_id}.json").write_text(
                json.dumps({"id": deck_id, "name": f"Deck {deck_id}", "format": "legacy"}),
                encoding="utf-8",
            )
        directory = root / ".deepdeck" / "agents" / agent_id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "agent.json").write_text(
            json.dumps(
                {
                    "schemaVersion": "deepdeck-programmatic-agent/v1",
                    "id": agent_id,
                    "name": f"Pilot {index}",
                    "format": "legacy",
                    "deckVersionIds": deck_ids,
                }
            ),
            encoding="utf-8",
        )


def test_random_decks_come_only_from_the_chosen_tags(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(competitions.deck_legality, "check", lambda root, deck: {"status": "legal"})
    _agents_with_decks(tmp_path)
    path = tmp_path / ".deepdeck" / "decks" / "deck-a2.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "tags": ["Meta"]}), "utf-8")
    store, _ = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    payload = {
        "type": "round_robin",
        "deck_tags": ["meta"],
        "entrants": [
            {"agent_id": "random", "name": "Random agent"},
            {"agent_id": "programmatic-aaaaaaaaaaaa", "deck_id": "random", "name": "Mine"},
        ],
    }
    for seed in range(4):
        drawn = store.create({**payload, "seed": seed})
        assert {p["deck_id"] for p in drawn["entrants"]} == {"deck-a2"}
        assert drawn["parameters"]["deckTags"] == ["meta"]
    untagged = {"agent_id": "programmatic-bbbbbbbbbbbb", "deck_id": "random", "name": "Other"}
    with pytest.raises(ValueError, match="masters no deck tagged meta"):
        store.create({**payload, "entrants": [payload["entrants"][1], untagged]})
    with pytest.raises(ValueError, match="Deck tags must be a list"):
        store.create({**payload, "deck_tags": "meta"})


def test_random_agents_and_decks_are_drawn_once_at_start_from_the_seed(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(competitions.deck_legality, "check", lambda root, deck: {"status": "legal"})
    _agents_with_decks(tmp_path)
    payload = {
        "type": "round_robin",
        "seed": 42,
        "legs": 3,
        "parallel_matches": 1,
        "entrants": [
            {"agent_id": "random", "deck_id": "random", "name": "Random agent"},
            {"agent_id": "random", "name": "Random agent"},
            {"agent_id": "programmatic-aaaaaaaaaaaa", "deck_id": "random", "name": "Mine"},
        ],
    }
    store, manager = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    c = store.create(payload)
    drawn = {p["id"]: p for p in c["entrants"]}
    for p in drawn.values():
        assert p["agent_id"] != "random" and p["deck_id"] != "random"
        assert p["randomDeck"] is True and p["deckName"] == f"Deck {p['deck_id']}"
    assert drawn["p1"]["randomAgent"] and drawn["p2"]["randomAgent"]
    assert "randomAgent" not in drawn["p3"]
    assert drawn["p3"]["agent_id"] == "programmatic-aaaaaaaaaaaa"
    assert drawn["p3"]["deck_id"] in {"deck-a1", "deck-a2"}
    # The default name becomes a memorable one; the drawn pilot (or its Playbook variant) stays
    # in pilotName, and the names typed in the builder are kept.
    assert drawn["p1"]["pilotName"].startswith("Pilot ")
    assert drawn["p1"].get("playbook", False) == ("· Playbook ·" in drawn["p1"]["pilotName"])
    assert not drawn["p1"]["name"].startswith(("Pilot", "Random"))
    assert drawn["p3"]["name"] == "Mine"
    assert len({p["name"] for p in drawn.values()}) == 3
    # Same seed, same draws; the draws are kept for every match of the event.
    _agents_with_decks(tmp_path / "again")
    again, _ = service(tmp_path / "again")
    monkeypatch.setattr(again, "_start", lambda: None)
    assert [
        (p["id"], p["agent_id"], p["deck_id"], p.get("playbook"))
        for p in again.create(payload)["entrants"]
    ] == [(p["id"], p["agent_id"], p["deck_id"], p.get("playbook")) for p in c["entrants"]]
    c["status"] = "running"
    for _ in range(9):
        store.tick(c)
        manager.jobs[str(len(manager.requests))].update(
            status="completed", details={"completed": 1, "winner": "batch-seat-1"}
        )
    store.tick(c)
    assert len(manager.requests) == 9
    seen: dict[tuple[str, str], set[str]] = {}
    for index, request in enumerate(manager.requests, 1):
        match = next(m for m in c["matches"] if m.get("jobId") == str(index))
        for seat, player in zip(request["seats"], match["players"], strict=True):
            seen.setdefault((player, seat["agent_id"]), set()).add(seat["deck_id"])
    for (player, agent_id), deck_ids in seen.items():
        assert agent_id == drawn[player]["agent_id"]
        assert deck_ids == {drawn[player]["deck_id"]}


def test_a_random_draw_never_picks_a_deck_that_cannot_be_made_legal(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _agents_with_decks(tmp_path)
    decks = tmp_path / ".deepdeck" / "decks"
    # Far under 60 cards: no legal Legacy copy can be made. Pilot 1 keeps only illegal decks.
    (decks / "deck-a1.json").write_text(
        json.dumps({"id": "deck-a1", "name": "Deck deck-a1", "format": "legacy",
                    "cards": [{"name": "Island", "quantity": 60, "section": "main",
                               "typeLine": "Basic Land — Island"}]}),
        encoding="utf-8",
    )
    for deck_id in ("deck-a2", "deck-b1", "deck-b2"):
        (decks / f"{deck_id}.json").write_text(
            json.dumps({"id": deck_id, "name": f"Deck {deck_id}", "format": "legacy",
                        "cards": [{"name": "Island", "quantity": 10, "section": "main"}]}),
            encoding="utf-8",
        )
    for seed in range(8):
        store, _ = service(tmp_path)
        monkeypatch.setattr(store, "_start", lambda: None)
        c = store.create(
            {
                "type": "round_robin",
                "seed": seed,
                "parallel_matches": 1,
                "entrants": [
                    {"agent_id": "random", "deck_id": "random", "name": "Random agent"},
                    {"agent_id": "programmatic-aaaaaaaaaaaa", "deck_id": "random", "name": "Mine"},
                ],
            }
        )
        assert {p["deck_id"] for p in c["entrants"]} == {"deck-a1"}
        assert c["entrants"][0]["agent_id"] == "programmatic-aaaaaaaaaaaa"
    with pytest.raises(ValueError, match="none of this agent's decks is legal"):
        store.create(
            {
                "type": "round_robin",
                "entrants": [
                    {"agent_id": "programmatic-bbbbbbbbbbbb", "deck_id": "random", "name": "B"},
                    {"agent_id": "programmatic-aaaaaaaaaaaa", "deck_id": "deck-a1", "name": "A"},
                ],
            }
        )


def test_random_agent_is_accepted_but_not_with_a_chosen_deck() -> None:
    c = create_competition(
        {
            "type": "single",
            "entrants": [{"agent_id": "random"}, {"agent_id": "random", "playbook": True}],
        }
    )
    assert [p["agent_id"] for p in c["entrants"]] == ["random", "random"]
    assert not any(p.get("playbook") for p in c["entrants"])
    with pytest.raises(ValueError, match="random deck"):
        create_competition(
            {
                "type": "single",
                "entrants": [{"agent_id": "random", "deck_id": "x"}, {"agent_id": "a"}],
            }
        )


def test_the_next_parallel_match_waits_for_free_memory(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 8)
    room = [False]
    monkeypatch.setattr(competitions, "admits_another_match", lambda: room[0])
    store, manager = service(tmp_path)
    c = event("round_robin", 4, parallel_matches=3)
    store._save(c)

    store.tick(c)
    assert len(manager.requests) == 1  # One match always plays, even when memory is short.
    room[0] = True
    store.tick(c)
    assert len(manager.requests) == 3


def test_parallel_matches_change_while_the_event_runs(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(competitions, "machine_parallel_matches", lambda: 8)
    store, manager = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    c = event("round_robin", 6, parallel_matches=4)
    store._save(c)
    store.tick(c)
    assert len(manager.requests) == 4

    changed = store.set_parallel_matches(c["id"], 1)
    assert changed["parallelMatches"] == 1
    for job in list(manager.jobs.values()):
        job.update(status="completed", details={"completed": 1, "winner": "batch-seat-1"})
    store.tick(changed)
    assert len(manager.requests) == 5  # the four finished; only one starts after them
    with pytest.raises(ValueError, match="Parallel matches"):
        store.set_parallel_matches(c["id"], 9)


def test_a_failed_match_can_be_retried_from_scratch(tmp_path: Path, monkeypatch: Any) -> None:
    store, _ = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    c = event("round_robin", 4)
    m = c["matches"][0]
    m.update(status="error", attempts=[{"jobId": "j1", "error": "timeout"}] * 4)
    store._save(c)

    retried = next(x for x in store.retry_match(c["id"], m["id"])["matches"] if x["id"] == m["id"])
    assert retried["status"] == "ready" and retried["attempts"] == []
    with pytest.raises(ValueError, match="Only a failed match"):
        store.retry_match(c["id"], m["id"])


def test_ai_entrants_get_memorable_names_stable_and_unique_with_the_pilot_kept(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A field of format pilots no longer reads as one repeated name."""
    from deepdeck_learner.competition_names import entrant_persona

    _agents_with_decks(tmp_path)
    monkeypatch.setattr(competitions.deck_legality, "check", lambda root, deck, **_: {"status": "ok"})
    store, _ = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    pilot = "programmatic-aaaaaaaaaaaa"
    entrants = [
        {"agent_id": pilot, "deck_id": "deck-a1", "name": "Pilot 0 · Deck deck-a1"},
        {"agent_id": pilot, "deck_id": "deck-a1", "name": "Pilot 0 · Playbook · Deck deck-a1",
         "playbook": True},
        {"agent_id": pilot, "deck_id": "deck-a1", "name": "Pilot 0 · Playbook v2 · Deck deck-a1",
         "playbook": "v2"},
        {"agent_id": pilot, "deck_id": "deck-a2", "name": "Pilot 0 · Deck deck-a2"},
        {"agent_id": pilot, "deck_id": "deck-a2", "name": "My own name"},
    ]
    first = store.create({"type": "round_robin", "seed": 1, "seeding": "registration",
                          "entrants": entrants})
    again = store.create({"type": "single", "seed": 9, "seeding": "registration",
                          "entrants": entrants[:2]})
    names = [p["name"] for p in first["entrants"]]
    assert len(set(names)) == 5 and names[4] == "My own name"
    assert not any(name.startswith("Pilot") for name in names[:4])
    # Same agent, variant and deck: the same name in another competition.
    assert [p["name"] for p in again["entrants"]] == names[:2]
    assert [p["pilotName"] for p in first["entrants"][:3]] == [
        "Pilot 0 · Deck deck-a1", "Pilot 0 · Playbook · Deck deck-a1",
        "Pilot 0 · Playbook v2 · Deck deck-a1",
    ]
    # A taken name moves the next entry to its next candidate.
    own = str(entrant_persona(pilot, None, "deck-a1", set())["nickname"])
    assert entrant_persona(pilot, None, "deck-a1", {own.casefold()})["nickname"] != own


def test_ai_entrants_are_characters_with_a_first_name_a_flag_and_a_portrait(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Gontran Lefèvre « Gobelin Comptable »: the same character for the same entry, never twice."""
    from deepdeck_learner.competition_names import COUNTRIES, entrant_persona

    _agents_with_decks(tmp_path)
    monkeypatch.setattr(competitions.deck_legality, "check", lambda root, deck, **_: {"status": "ok"})
    store, _ = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    pilot = "programmatic-aaaaaaaaaaaa"
    entrants = [
        {"agent_id": pilot, "deck_id": "deck-a1", "name": "Pilot 0 · Deck deck-a1"},
        {"agent_id": pilot, "deck_id": "deck-a2", "name": "Pilot 0 · Deck deck-a2"},
        {"agent_id": pilot, "deck_id": "deck-a2", "name": "My own name"},
    ]
    first = store.create({"type": "single", "seed": 1, "seeding": "registration",
                          "entrants": entrants})
    again = store.create({"type": "single", "seed": 5, "seeding": "registration",
                          "entrants": [entrants[0], entrants[2]]})
    one, two, own = first["entrants"]
    for p in (one, two):
        persona = p["persona"]
        assert persona["firstName"] in p["name"] and persona["country"] in COUNTRIES
        assert persona["lastName"] in p["name"]
        assert p["name"].endswith(f" « {persona['nickname']} »")
        assert isinstance(persona["portrait"], int)
    assert one["name"] != two["name"]
    assert again["entrants"][0]["name"] == one["name"]
    assert again["entrants"][0]["persona"] == one["persona"]
    # A typed name stays; the entrant still gets its flag and portrait.
    assert own["name"] == "My own name" and set(own["persona"]) == {"country", "portrait"}
    assert entrant_persona(pilot, None, "deck-a1", set()) == entrant_persona(
        pilot, None, "deck-a1", set()
    )


def test_a_random_deck_skips_decks_with_warnings_unless_the_field_includes_them(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _agents_with_decks(tmp_path)
    decks = tmp_path / ".deepdeck" / "decks"
    for deck_id in ("deck-a1", "deck-a2"):
        (decks / f"{deck_id}.json").write_text(
            json.dumps({"id": deck_id, "name": f"Deck {deck_id}", "format": "legacy",
                        "cards": [{"name": "Island", "quantity": 60, "section": "main"}]}),
            encoding="utf-8",
        )
    # deck-a1 plays an adjusted copy (a warning); deck-a2 is clean.
    monkeypatch.setattr(
        competitions.deck_legality,
        "check",
        lambda root, deck, **_: {
            "status": "adjusted" if deck.get("id") == "deck-a1" else "ok",
            "problems": [],
            "changes": [],
        },
    )
    pilot = "programmatic-aaaaaaaaaaaa"

    def drawn(seed: int, include: bool | None = None) -> str:
        store, _ = service(tmp_path)
        monkeypatch.setattr(store, "_start", lambda: None)
        payload: dict[str, Any] = {
            "type": "round_robin",
            "seed": seed,
            "entrants": [
                {"agent_id": pilot, "deck_id": "random", "name": "Mine"},
                {"agent_id": pilot, "deck_id": "deck-a2", "name": "Other"},
            ],
        }
        if include is not None:
            payload["include_flagged_decks"] = include
        return str(store.create(payload)["entrants"][0]["deck_id"])

    assert {drawn(seed) for seed in range(8)} == {"deck-a2"}
    assert {drawn(seed, include=True) for seed in range(16)} == {"deck-a1", "deck-a2"}


def _series(tmp_path: Path, wins: int = 3) -> tuple[CompetitionService, SeriesManager, dict[str, Any]]:
    (tmp_path / ".deepdeck").mkdir(exist_ok=True)
    manager = SeriesManager()
    store = CompetitionService(tmp_path, manager)
    c = event("single", 2, playoff_wins=wins)
    store._save(c)
    store.tick(c)
    return store, manager, c


class SeriesManager(FakeManager):
    def __init__(self) -> None:
        super().__init__()
        self.last: list[bool] = []

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        job = super().create(payload)
        job["details"] = {"series": payload["series"], "recentGames": []}
        return job

    def set_last_game(self, _key: str, last: bool) -> None:
        self.last.append(last)

    def play(self, key: str, *seats: int | None) -> None:
        details = self.jobs[key]["details"]
        for seat in seats:
            number = len(details["recentGames"]) + 1
            game = {"completed": number, "winner": f"batch-seat-{seat}" if seat else None, "replayId": f"{key}-{number}"}
            details["recentGames"].append(game)
            details.update(game)


def test_one_worker_plays_a_whole_series(tmp_path: Path) -> None:
    store, manager, c = _series(tmp_path)
    request, match = manager.requests[0], c["matches"][0]
    assert request["games"] == 5
    assert request["series"] == {
        "winsNeeded": 3, "wins": {"batch-seat-1": 0, "batch-seat-2": 0}, "alternate": True,
    }
    manager.play("1", 1, 2)
    store.tick(c)
    store.tick(c)  # (a game is recorded once)
    assert match["status"] == "playing" and match["seriesWins"] == [1, 1]
    assert [g["replayId"] for g in match["seriesGames"]] == ["1-1", "1-2"]
    manager.play("1", 1, 1)
    store.tick(c)
    assert c["status"] == "completed" and c["champion"] == match["players"][0]
    assert len(manager.requests) == 1 and c["activeJobs"] == [] and c["error"] is None


def test_a_paused_series_goes_on_where_it_stopped(tmp_path: Path) -> None:
    store, manager, c = _series(tmp_path)
    c["status"] = "pausing"
    store.tick(c)
    assert manager.last[-1] is True
    manager.play("1", 2)
    manager.jobs["1"]["status"] = "completed"
    store.tick(c)
    assert c["status"] == "paused" and c["matches"][0]["status"] == "ready" and c["error"] is None
    c["status"] = "running"
    store.tick(c)
    assert manager.requests[1]["games"] == 4
    assert manager.requests[1]["series"]["wins"] == {"batch-seat-1": 0, "batch-seat-2": 1}
    assert manager.requests[1]["starting_seat"] != manager.requests[0]["starting_seat"]
    assert manager.requests[1]["seed"] == manager.requests[0]["seed"] + 1
    manager.play("2", 2)
    store.tick(c)
    assert manager.last[-1] is False and c["matches"][0]["seriesWins"] == [0, 2]


def test_a_series_worker_that_fails_keeps_the_games_played(tmp_path: Path) -> None:
    store, manager, c = _series(tmp_path)
    manager.play("1", 1)
    manager.jobs["1"].update(status="failed", logs=["Engine failed"])
    store.tick(c)
    match = c["matches"][0]
    assert c["status"] == "paused" and c["error"] == "Engine failed"
    assert match["status"] == "error" and match["seriesWins"] == [1, 0]


def test_a_drawn_series_game_stops_the_series_once(tmp_path: Path) -> None:
    store, manager, c = _series(tmp_path)
    manager.play("1", None)
    store.tick(c)
    match = c["matches"][0]
    assert c["status"] == "paused" and match["status"] == "error" and "draw" in c["error"]
    assert manager.jobs["1"]["status"] == "stopped" and c["activeJobs"] == []


def test_each_game_of_a_series_has_the_whole_time(tmp_path: Path) -> None:
    store, manager, c = _series(tmp_path)
    now = datetime.now(timezone.utc)
    limit = c["playSettings"]["matchTimeoutSeconds"]
    job = manager.jobs["1"]
    job["started_at"] = (now - timedelta(seconds=5 * limit)).isoformat()
    job["details"]["gameStartedAt"] = now.isoformat()
    store.tick(c)
    assert c["matches"][0]["status"] == "playing"
    job["details"]["gameStartedAt"] = (now - timedelta(seconds=limit + 61)).isoformat()
    store.tick(c)
    assert c["matches"][0]["status"] == "error" and job["status"] == "stopped"


def test_manual_start_plays_one_match_each_time_it_is_asked(
    tmp_path: Path, monkeypatch: Any
) -> None:
    store, manager = service(tmp_path)
    monkeypatch.setattr(store, "_start", lambda: None)
    c = event("single", 4, parallel_matches=2, manual_start=True)
    store._save(c)
    store.tick(c)
    assert (c["status"], c.get("error"), manager.requests) == ("paused", None, [])

    for played in (1, 2, 3):
        store.control(c["id"], "resume")
        c = store.get(c["id"])
        store.tick(c)
        assert (c["status"], len(manager.requests)) == ("running", played)
        manager.jobs[str(played)].update(
            status="completed", details={"completed": 1, "winner": "batch-seat-1"}
        )
        store.tick(c)
        assert len(manager.requests) == played
        assert c["status"] == ("completed" if played == 3 else "paused")
        assert c.get("error") is None
