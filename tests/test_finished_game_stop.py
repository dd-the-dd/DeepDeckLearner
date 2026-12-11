"""A stop that arrives after a game ended must not erase its result."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_learner.competition_recordings import recover_completed_result
from deepdeck_learner.competitions import CompetitionService, create_competition
from deepdeck_learner.jobs import Job, JobManager

BATCH = "d63795b18beb48c2"


class FinishingProcess:
    """A worker that is still saving statistics, then exits normally."""

    def __init__(self) -> None:
        self.waited: list[float | None] = []
        self.done = False

    def poll(self) -> int | None:
        return 0 if self.done else None

    def wait(self, timeout: float | None = None) -> int:
        self.waited.append(timeout)
        self.done = True
        return 0


def _table_job(root: Path, **details: object) -> Job:
    artifact = root / ".deepdeck/batches" / BATCH
    artifact.mkdir(parents=True)
    return Job(
        id="table-job",
        kind="playtest.table",
        label="Competition table",
        argv=[],
        status="running",
        artifact_path=str(artifact),
        details={"total": 1, "completed": 0, **details},
    )


def test_leaving_after_the_last_game_finished_lets_the_worker_save_its_result(
    tmp_path: Path,
) -> None:
    manager = JobManager(tmp_path)
    job = _table_job(tmp_path)
    manager._consume_process_marker(
        job,
        "DEEPDECK_RECORDING_STATUS "
        + json.dumps(
            {
                "schemaVersion": "deepdeck-recording-status/v1",
                "batchId": BATCH,
                "gameIndex": 1,
                "saved": True,
                "replayId": f"batch-{BATCH}-0001",
                "gameStatus": "completed",
            }
        ),
    )
    assert job.details is not None and job.details["recordedGameIndex"] == 1
    process = FinishingProcess()
    job.process = process  # type: ignore[assignment]
    manager._jobs[job.id] = job
    manager.stop(job.id)
    assert process.waited and process.waited[0] is not None and process.waited[0] >= 60
    assert not job.stop_requested and job.status == "running"
    assert not (Path(str(job.artifact_path)) / "stop.request").exists()


def test_leaving_a_game_in_progress_still_stops_it(tmp_path: Path) -> None:
    manager = JobManager(tmp_path)
    job = _table_job(tmp_path, recordingStatus="interrupted", recordedGameIndex=1)
    manager._jobs[job.id] = job
    manager.stop(job.id)
    assert job.stop_requested and job.status == "stopped"
    assert (Path(str(job.artifact_path)) / "stop.request").exists()


def test_stopping_a_completed_job_keeps_it_completed(tmp_path: Path) -> None:
    manager = JobManager(tmp_path)
    job = _table_job(tmp_path)
    job.status = "completed"
    manager._jobs[job.id] = job
    stopped = manager.stop(job.id)
    assert stopped is not None and stopped["status"] == "completed"
    assert not job.stop_requested


def _competition_with_stopped_worker(
    root: Path, game_status: str, winner: str | None
) -> tuple[CompetitionService, dict[str, Any], dict[str, Any], Job]:
    event = create_competition(
        {"type": "single", "seed": 1, "entrants": [{"agent_id": "a"}, {"agent_id": "b"}]}
    )
    match = event["matches"][0]
    job = _table_job(root)
    job.status = "stopped"
    job.logs.append("Stop requested by user.")
    spec = {
        "id": BATCH,
        "games": 1,
        "competitionId": event["id"],
        "competitionMatchId": match["id"],
        "seats": [{"agentId": "agent-a"}, {"agentId": "agent-b"}],
    }
    (root / ".deepdeck/batches" / BATCH / "batch-spec.json").write_text(
        json.dumps(spec), encoding="utf-8"
    )
    replay = {
        "schemaVersion": "deepdeck-replay/v1",
        "id": f"batch-{BATCH}-0001",
        "metadata": {
            "batchId": BATCH,
            "competitionId": event["id"],
            "competitionMatchId": match["id"],
            "gameStatus": game_status,
            "decks": ["deck-a", "deck-b"],
            "deckNames": ["A", "B"],
            "outcome": {"winner": winner},
            "matchState": {
                "phase": "complete",
                "winnerPlayerId": winner,
                "winsByPlayerId": {"batch-seat-1": 0, "batch-seat-2": 2},
            },
        },
        "frames": [],
    }
    path = root / ".deepdeck/agents/agent-a/replays" / f"{replay['id']}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(replay), encoding="utf-8")
    manager = JobManager(root)
    manager._persist(job)
    service = CompetitionService(root, manager)
    event.update(status="running", activeJobId=job.id, activeMatchId=match["id"])
    match.update(status="playing", jobId=job.id)
    return service, event, match, job


def test_competition_records_a_finished_game_whose_worker_was_stopped(tmp_path: Path) -> None:
    service, event, match, job = _competition_with_stopped_worker(
        tmp_path, "completed", "batch-seat-2"
    )
    assert recover_completed_result(tmp_path, event["id"], match["id"], job.public())
    service.tick(event)
    assert match["status"] == "done" and match["winner"] == match["players"][1]
    assert match["score"] == [0, 2] and match["replayId"] == f"batch-{BATCH}-0001"
    assert event["status"] != "paused"


def test_a_finished_game_is_recovered_when_the_data_folder_is_a_link(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    _, event, match, job = _competition_with_stopped_worker(real, "completed", "batch-seat-2")
    app = tmp_path / "app"
    app.mkdir()
    try:
        (app / ".deepdeck").symlink_to(real / ".deepdeck", target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available")
    result = recover_completed_result(app, event["id"], match["id"], job.public())
    assert result and result["replayId"] == f"batch-{BATCH}-0001"


@pytest.mark.parametrize(("status", "winner"), [("interrupted", None), ("completed", None)])
def test_an_unfinished_recording_never_becomes_a_result(
    tmp_path: Path, status: str, winner: str | None
) -> None:
    service, event, match, _ = _competition_with_stopped_worker(tmp_path, status, winner)
    service.tick(event)
    assert match["status"] == "error" and match["winner"] is None
    assert event["status"] == "paused"
