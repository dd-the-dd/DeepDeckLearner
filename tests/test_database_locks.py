"""A busy Learner database makes writers wait; it never strands a job."""

from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from deepdeck_learner import database
from deepdeck_learner.database import connect, with_retry
from deepdeck_learner.jobs import Job, JobManager
from deepdeck_learner.statistics_store import iter_rows, write_match_results


def test_two_concurrent_writers_wait_for_each_other_instead_of_failing(tmp_path):
    path = tmp_path / "learner.db"
    with connect(path) as db:
        db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, payload TEXT)")
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    holder = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")  # Another writer owns the lock...
    holder.execute("INSERT INTO jobs VALUES ('first', '{}')")
    released = threading.Event()

    def release_later():
        time.sleep(0.4)
        holder.execute("COMMIT")
        released.set()

    threading.Thread(target=release_later).start()
    started = time.monotonic()
    with connect(path) as db:  # ...so this write waits for it, then succeeds.
        db.execute("INSERT INTO jobs VALUES ('second', '{}')")
    assert released.is_set() and time.monotonic() - started >= 0.3
    with connect(path) as db:
        assert {row[0] for row in db.execute("SELECT id FROM jobs")} == {"first", "second"}
    holder.close()


def test_a_lock_that_outlasts_the_wait_is_retried_a_bounded_number_of_times():
    calls = []

    def fails(message, until):
        def operation():
            calls.append(message)
            if len(calls) < until:
                raise sqlite3.OperationalError(message)
            return "saved"

        return operation

    assert with_retry(fails("database is locked", 3), sleep=lambda _: None) == "saved"
    assert len(calls) == 3
    calls.clear()
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        with_retry(fails("database is locked", 99), attempts=3, sleep=lambda _: None)
    assert len(calls) == 3  # Bounded: it gives up instead of waiting forever.
    calls.clear()
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        with_retry(fails("no such table: x", 99), sleep=lambda _: None)
    assert len(calls) == 1  # Only a busy database is retried.


def _stored_status(manager: JobManager, job_id: str) -> str | None:
    with connect(manager.database_path) as db:
        row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
    return json.loads(row[0])["status"] if row else None


def test_a_locked_database_never_kills_the_job_and_its_final_state_is_saved_later(
    tmp_path, monkeypatch
):
    manager = JobManager(tmp_path)
    monkeypatch.setattr(database, "RETRY_DELAY_SECONDS", 0)
    job = Job(id="batch-job", kind="playtest.batch", label="1 game legacy AI batch", argv=[])
    job.status = "running"
    manager._persist(job)
    original = manager._write_job
    busy = {"on": True}

    def write(item):
        if busy["on"]:
            raise sqlite3.OperationalError("database is locked")
        original(item)

    monkeypatch.setattr(manager, "_write_job", write)
    job.status = "completed"
    manager._persist(job)  # Busy: must not raise into the job thread.
    assert _stored_status(manager, job.id) == "running"
    busy["on"] = False
    assert manager.flush_unsaved() == 0
    assert _stored_status(manager, job.id) == "completed"


def test_an_unexpected_error_in_a_job_marks_it_failed_instead_of_running(tmp_path, monkeypatch):
    manager = JobManager(tmp_path)
    job = Job(id="crash-job", kind="dependency.engine.start", label="Engine", argv=["x"])

    def explode(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(manager, "_child_environment", explode)
    manager._run(job)
    assert job.status == "failed"
    assert _stored_status(manager, job.id) == "failed"
    assert any("unexpected error" in line for line in job.logs)


def _entry(match: str):
    return [({"agentId": "programmatic-a"}, {"replayId": match, "result": "win"}, None)]


def test_a_statistics_reader_does_not_make_a_finished_game_wait(tmp_path, monkeypatch):
    import deepdeck_learner.statistics_store as store

    write_match_results(tmp_path, _entry("game-1"))
    write_match_results(tmp_path, _entry("game-2"))
    reader = iter_rows(tmp_path)
    next(reader)  # A slow page is half-way through the rows...
    monkeypatch.setattr(store, "WRITE_WAIT_SECONDS", 1.0)
    errors = []

    def save():
        try:
            write_match_results(tmp_path, _entry("game-3"))
        except OSError as error:
            errors.append(error)

    worker = threading.Thread(target=save)  # ...while another game saves its result.
    worker.start()
    worker.join(5)
    assert errors == []
    assert len(list(iter_rows(tmp_path))) == 3
    reader.close()
