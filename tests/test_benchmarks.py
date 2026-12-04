from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.programmatic import load_programmatic_agent
from deepdeck_learner.agent_studio import create_agent, find_agent
from deepdeck_learner.benchmarks import (
    BenchmarkService,
    create_benchmark,
    record,
    summarize,
    wilson_interval,
)


def _deck(root: Path, version_id: str, name: str) -> None:
    path = root / ".deepdeck" / "decks" / f"{version_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": version_id,
                "name": name,
                "version": 1,
                "format": "legacy",
                "playableCardCount": 60,
                "cards": [
                    {
                        "id": "island",
                        "name": "Island",
                        "typeLine": "Basic Land — Island",
                        "section": "main",
                        "quantity": 60,
                        "rules": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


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


def finish_job(manager: FakeManager, key: str, rounds: list[str | None]) -> None:
    """Complete a job; rounds name each game's winner: "me", "them" or None."""
    seat = {"me": "batch-seat-1", "them": "batch-seat-2", None: None}
    wins = {"batch-seat-1": rounds.count("me"), "batch-seat-2": rounds.count("them")}
    winner = max(wins, key=lambda key: wins[key]) if max(wins.values()) >= 2 else None
    manager.jobs[key].update(
        status="completed",
        details={
            "completed": 1,
            "winner": winner,
            "replayId": f"replay-{key}",
            "winsByPlayerId": wins,
            "rounds": [
                {"gameNumber": number, "winnerPlayerId": seat[name]}
                for number, name in enumerate(rounds, start=1)
            ],
        },
    )


@pytest.fixture
def workspace(tmp_path: Path) -> tuple[Path, str]:
    for version_id, name in (("mine", "My Deck"), ("burn", "Burn"), ("control", "Control")):
        _deck(tmp_path, version_id, name)
    pilot = create_agent(
        tmp_path, {"name": "My Pilot", "format": "legacy", "deckVersionIds": ["mine"]}
    )
    return tmp_path, pilot["id"]


def test_wilson_interval_matches_known_values() -> None:
    assert wilson_interval(0, 0) is None
    low, high = wilson_interval(50, 100) or [0.0, 0.0]
    assert low == pytest.approx(0.4038, abs=1e-4)
    assert high == pytest.approx(0.5962, abs=1e-4)
    assert wilson_interval(10, 10)[1] == pytest.approx(1.0)  # type: ignore[index]


def test_record_counts_draws_as_non_wins() -> None:
    result = record(["win", "loss", "draw", "win"])
    assert result["wins"] == 2
    assert result["losses"] == 1
    assert result["draws"] == 1
    assert result["winRate"] == 0.5


def test_summary_splits_game_one_post_sideboard_and_play_draw() -> None:
    b = create_benchmark(
        {
            "agent_id": "a",
            "deck_id": "mine",
            "opponents": [{"baseline": "reference", "deck_id": "burn"}],
            "matches_per_opponent": 2,
            "seed": 1,
        }
    )
    first, second = b["matches"]
    assert first["subjectStarts"] and not second["subjectStarts"]
    first.update(
        status="done",
        result={
            "winner": "batch-seat-1",
            "rounds": [
                {"gameNumber": 1, "winnerPlayerId": "batch-seat-1"},
                {"gameNumber": 2, "winnerPlayerId": "batch-seat-1"},
            ],
        },
    )
    second.update(
        status="done",
        result={
            "winner": "batch-seat-2",
            "rounds": [
                {"gameNumber": 1, "winnerPlayerId": "batch-seat-2"},
                {"gameNumber": 2, "winnerPlayerId": "batch-seat-1"},
                {"gameNumber": 3, "winnerPlayerId": "batch-seat-2"},
            ],
        },
    )

    summary = summarize(b)

    assert summary["matches"]["wins"] == 1 and summary["matches"]["losses"] == 1
    assert summary["games"]["total"] == 5 and summary["games"]["wins"] == 3
    assert summary["gameOne"]["wins"] == 1 and summary["gameOne"]["losses"] == 1
    assert summary["postSideboard"]["wins"] == 2 and summary["postSideboard"]["losses"] == 1
    assert summary["gameOneOnThePlay"]["wins"] == 1
    assert summary["gameOneOnTheDraw"]["losses"] == 1
    assert summary["byOpponent"][0]["matches"]["total"] == 2
    assert summary["progress"] == {"done": 2, "errors": 0, "total": 2}


def test_create_rejects_bad_requests() -> None:
    base = {"agent_id": "a", "deck_id": "d", "opponents": [{"baseline": "random", "deck_id": "x"}]}
    for extra in (
        {"opponents": []},
        {"opponents": [{"baseline": "chaos", "deck_id": "x"}]},
        {"opponents": [{"deck_id": "x"}]},
        {"matches_per_opponent": 0},
        {"parallel_matches": 9},
        {"deck_id": ""},
    ):
        with pytest.raises(ValueError):
            create_benchmark({**base, **extra})


def test_benchmark_runs_parallel_matches_against_baselines(
    workspace: tuple[Path, str],
) -> None:
    root, pilot = workspace
    manager = FakeManager()
    service = BenchmarkService(root, manager)
    service._start = lambda: None  # type: ignore[method-assign]

    b = service.create(
        {
            "name": "Gauntlet",
            "agent_id": pilot,
            "deck_id": "mine",
            "opponents": [
                {"baseline": "random", "deck_id": "burn"},
                {"baseline": "reference", "deck_id": "control"},
            ],
            "matches_per_opponent": 3,
            "parallel_matches": 2,
            "seed": 7,
        }
    )
    random_id, reference_id = (o["agentId"] for o in b["opponents"])
    assert random_id != reference_id
    assert b["subject"]["deckName"] == "My Deck"
    assert [o["deckName"] for o in b["opponents"]] == ["Burn", "Control"]

    service.tick(b)
    assert len(manager.requests) == 2
    request = manager.requests[0]
    assert request["kind"] == "playtest.batch" and request["games"] == 1
    assert request["seats"][0] == {"kind": "agent", "agent_id": pilot, "deck_id": "mine"}
    assert request["seats"][1]["agent_id"] == random_id
    assert [r["starting_seat"] for r in manager.requests] == [1, 2]

    finish_job(manager, "1", ["me", "me"])
    manager.jobs["2"].update(status="failed", logs=["Engine crashed"])
    service.tick(b)
    # The failure is not a loss and does not stop the other matches.
    assert b["status"] == "running"
    assert [m["status"] for m in b["matches"]][:3] == ["done", "error", "playing"]

    while b["status"] == "running":
        for active in list(b["activeJobs"]):
            finish_job(manager, active["jobId"], ["them", "me", "them"])
        service.tick(b)

    saved = service.get(b["id"])
    assert saved["status"] == "completed"
    summary = saved["summary"]
    assert summary["progress"] == {"done": 5, "errors": 1, "total": 6}
    # The headline is the field only; the random baseline is a separate check.
    assert summary["matches"]["total"] == 3 and summary["matches"]["losses"] == 3
    assert summary["randomCheck"]["wins"] == 1 and summary["randomCheck"]["losses"] == 1
    assert summary["randomCheck"]["passed"] is False
    assert summary["byOpponent"][0]["matches"]["total"] == 2
    assert summary["byOpponent"][1]["matches"]["total"] == 3


def test_baseline_agents_are_reused_and_learn_new_decks(workspace: tuple[Path, str]) -> None:
    root, pilot = workspace
    service = BenchmarkService(root, FakeManager())
    service._start = lambda: None  # type: ignore[method-assign]
    payload = {"agent_id": pilot, "deck_id": "mine", "seed": 1}

    first = service.create({**payload, "opponents": [{"baseline": "random", "deck_id": "burn"}]})
    second = service.create(
        {**payload, "opponents": [{"baseline": "random", "deck_id": "control"}]}
    )

    agent_id = first["opponents"][0]["agentId"]
    assert second["opponents"][0]["agentId"] == agent_id
    directory, policy = find_agent(root, agent_id)
    assert policy["deckVersionIds"] == ["burn", "control"]
    agent, _ = load_programmatic_agent(directory)
    assert type(agent).__name__ == "RandomAgent"


def test_stop_lets_running_matches_finish(workspace: tuple[Path, str]) -> None:
    root, pilot = workspace
    manager = FakeManager()
    service = BenchmarkService(root, manager)
    service._start = lambda: None  # type: ignore[method-assign]
    b = service.create(
        {
            "agent_id": pilot,
            "deck_id": "mine",
            "opponents": [{"baseline": "reference", "deck_id": "burn"}],
            "matches_per_opponent": 5,
            "parallel_matches": 1,
            "seed": 1,
        }
    )
    service.tick(b)
    b = service.stop(b["id"])
    assert b["status"] == "stopping"
    finish_job(manager, "1", ["me", "me"])
    service.tick(b)
    assert b["status"] == "stopped"
    assert len(manager.requests) == 1
    assert service.get(b["id"])["summary"]["matches"]["wins"] == 1


def test_a_dispatch_that_cannot_start_stops_the_benchmark(workspace: tuple[Path, str]) -> None:
    root, pilot = workspace
    manager = FakeManager()

    def refuse(payload: dict[str, Any]) -> dict[str, Any]:
        raise ValueError("Engine unavailable")

    manager.create = refuse  # type: ignore[method-assign]
    service = BenchmarkService(root, manager)
    service._start = lambda: None  # type: ignore[method-assign]
    b = service.create(
        {
            "agent_id": pilot,
            "deck_id": "mine",
            "opponents": [{"baseline": "random", "deck_id": "burn"}],
            "seed": 1,
        }
    )
    service.tick(b)
    assert b["status"] == "stopped"
    assert b["error"] == "Engine unavailable"
    assert all(m["status"] == "ready" for m in b["matches"])


def test_restart_never_relaunches_and_does_not_count_lost_matches(
    workspace: tuple[Path, str],
) -> None:
    root, pilot = workspace
    manager = FakeManager()
    service = BenchmarkService(root, manager)
    service._start = lambda: None  # type: ignore[method-assign]
    b = service.create(
        {
            "agent_id": pilot,
            "deck_id": "mine",
            "opponents": [{"baseline": "random", "deck_id": "burn"}],
            "seed": 1,
        }
    )
    service.tick(b)

    restarted = BenchmarkService(root, manager).get(b["id"])

    assert restarted["status"] == "stopped"
    assert restarted["summary"]["matches"]["total"] == 0
    assert restarted["summary"]["progress"]["errors"] == 3


def test_random_baseline_is_a_short_check_and_counts_can_be_set_per_opponent() -> None:
    b = create_benchmark(
        {
            "agent_id": "a",
            "deck_id": "mine",
            "opponents": [
                {"baseline": "random", "deck_id": "burn"},
                {"agent_id": "delver", "deck_id": "burn"},
                {"agent_id": "control", "deck_id": "control", "matches": 4},
            ],
            "seed": 1,
        }
    )

    counts = [o["matches"] for o in b["opponents"]]
    assert counts == [3, 10, 4]
    assert len(b["matches"]) == 17
    assert summarize(b)["randomCheck"]["passed"] is None
    assert b["playSettings"]["aiSpeed"] == "1s"


def test_difference_interval_and_verdicts() -> None:
    from deepdeck_learner.benchmarks import compare_records, difference_interval

    low, high = difference_interval(60, 100, 40, 100) or [0.0, 0.0]
    assert low == pytest.approx(0.0614, abs=1e-3) and high == pytest.approx(0.3281, abs=1e-3)
    assert (
        compare_records(record(["win"] * 60 + ["loss"] * 40), record(["win"] * 40 + ["loss"] * 60))[
            "verdict"
        ]
        == "better"
    )
    assert compare_records(record(["win", "loss"]), record(["loss", "win"]))["verdict"] == (
        "inconclusive"
    )
    assert compare_records(record([]), record(["win"]))["verdict"] == "no-data"


def test_deck_variant_copies_the_base_and_applies_changes(
    workspace: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from deepdeck_learner import deck_workshop

    root, _ = workspace
    resolved: list[str] = []

    def fake_scryfall(name: str) -> dict[str, Any]:
        resolved.append(name)
        return {"id": f"id-{name}", "name": name, "type_line": "Basic Land — Forest"}

    monkeypatch.setattr(deck_workshop, "_scryfall_card", fake_scryfall)
    base_path = root / ".deepdeck" / "decks" / "mine.json"
    before = base_path.read_text(encoding="utf-8")

    variant = deck_workshop.create_deck_variant(
        root,
        {
            "base_deck_id": "mine",
            "name": "My Deck +2 Forest",
            "changes": [
                {"name": "Island", "delta": -2},
                {"name": "Forest", "delta": 2},
            ],
        },
    )

    assert base_path.read_text(encoding="utf-8") == before
    quantities = {card["name"]: card["quantity"] for card in variant["cards"]}
    assert quantities == {"Island": 58, "Forest": 2}
    assert resolved == ["Forest"]  # known cards keep their metadata
    assert variant["origin"]["baseDeckId"] == "mine"
    snapshot = json.loads(
        (root / ".deepdeck" / "decks" / f"{variant['id']}.json").read_text(encoding="utf-8")
    )
    assert snapshot["format"] == "legacy"
    with pytest.raises(ValueError, match="only 60 Island"):
        deck_workshop.create_deck_variant(
            root, {"base_deck_id": "mine", "changes": [{"name": "Island", "delta": -61}]}
        )


def test_comparison_plays_each_deck_on_the_same_opponents_and_seeds(
    workspace: tuple[Path, str],
) -> None:
    root, pilot = workspace
    _deck(root, "variant", "My Deck v2")
    manager = FakeManager()
    service = BenchmarkService(root, manager)
    service._start = lambda: None  # type: ignore[method-assign]

    comparison = service.create_comparison(
        {
            "name": "Two more Forests",
            "agent_id": pilot,
            "deck_ids": ["mine", "variant"],
            "opponents": [{"baseline": "reference", "deck_id": "burn"}],
            "matches_per_opponent": 4,
            "parallel_matches": 8,
            "seed": 99,
        }
    )

    # The pilot learned the variant so the same agent plays both versions.
    assert "variant" in find_agent(root, pilot)[1]["deckVersionIds"]
    base_id, variant_id = comparison["benchmarkIds"]
    for benchmark_id in (base_id, variant_id):
        b = service.get(benchmark_id)
        assert b["parallelMatches"] == 4
        service.tick(b)
    base_requests, variant_requests = manager.requests[:4], manager.requests[4:]
    assert [r["seed"] for r in base_requests] == [r["seed"] for r in variant_requests]
    assert [r["seats"][0]["deck_id"] for r in variant_requests] == ["variant"] * 4

    # Base wins 1 of 4, the variant wins all 4 on the same seeds.
    for index, request in enumerate(manager.requests, start=1):
        is_variant = request["seats"][0]["deck_id"] == "variant"
        finish_job(
            manager, str(index), ["me", "me"] if is_variant or index == 1 else ["them", "them"]
        )
    for benchmark_id in (base_id, variant_id):
        b = service.get(benchmark_id)
        service.tick(b)

    result = service.get_comparison(comparison["id"])
    assert result["status"] == "completed"
    against = result["variants"][0]["againstBase"]
    assert against["matches"]["difference"] == pytest.approx(0.75)
    assert against["pairs"] == {"total": 4, "variantOnly": 3, "baseOnly": 0}
    assert against["matches"]["verdict"] in {"better", "inconclusive"}
    assert [d["deckName"] for d in result["decks"]] == ["My Deck", "My Deck v2"]


def test_comparison_needs_two_to_four_distinct_decks(workspace: tuple[Path, str]) -> None:
    root, pilot = workspace
    service = BenchmarkService(root, FakeManager())
    for decks in (["mine"], ["mine", "mine"], ["a", "b", "c", "d", "e"]):
        with pytest.raises(ValueError):
            service.create_comparison(
                {
                    "agent_id": pilot,
                    "deck_ids": decks,
                    "opponents": [{"baseline": "reference", "deck_id": "burn"}],
                }
            )
