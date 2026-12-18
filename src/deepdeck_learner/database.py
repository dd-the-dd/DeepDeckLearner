"""One way to open the Learner's SQLite files.

Several threads and processes share ``.deepdeck/learner.db`` (jobs, benchmarks,
competitions, the League queue). SQLite allows one writer at a time, so every
connection waits for the lock instead of failing at once, and the database runs
in write-ahead-log mode so readers never block a writer.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

BUSY_TIMEOUT_SECONDS = 30.0
RETRY_ATTEMPTS = 4
RETRY_DELAY_SECONDS = 0.25

T = TypeVar("T")

_wal_ready: set[Path] = set()
_wal_guard = threading.Lock()


def connect(path: Path, **options: Any) -> sqlite3.Connection:
    """Open ``path``, waiting up to ``BUSY_TIMEOUT_SECONDS`` for another writer."""
    options.setdefault("timeout", BUSY_TIMEOUT_SECONDS)
    connection: sqlite3.Connection = sqlite3.connect(path, **options)
    if not options.get("uri"):
        _enable_wal(Path(path), connection)
    return connection


def _enable_wal(path: Path, connection: sqlite3.Connection) -> None:
    key = path.resolve()
    with _wal_guard:
        if key in _wal_ready:
            return
    try:
        # The mode is stored in the file: one switch per database is enough.
        mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
    except sqlite3.Error:
        return  # Busy or read-only: stay in the current mode, try next time.
    if mode and str(mode[0]).lower() == "wal":
        with _wal_guard:
            _wal_ready.add(key)


def is_lock_error(error: BaseException) -> bool:
    text = str(error).lower()
    return isinstance(error, sqlite3.OperationalError) and ("locked" in text or "busy" in text)


def with_retry(
    operation: Callable[[], T],
    *,
    attempts: int = RETRY_ATTEMPTS,
    delay: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run ``operation``; if the database stays locked, try again a bounded number of times."""
    delay = RETRY_DELAY_SECONDS if delay is None else delay
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except sqlite3.OperationalError as error:
            if attempt == attempts or not is_lock_error(error):
                raise
            sleep(delay * attempt)
    raise AssertionError("unreachable")
