"""Keep game processes from exhausting the machine's memory.

Two guards:

- `admits_another_match` keeps a reserve of free memory: a competition starts another
  match only while the machine still has `DEEPDECK_MEMORY_RESERVE_MB` (default 4096) free.
- `cap_process_memory` puts one game process in a Windows job object whose per-process
  memory limit is `DEEPDECK_MATCH_MEMORY_LIMIT_MB` (default 3072). The operating system
  enforces it: a runaway match fails on its own with an out-of-memory error instead of
  starving the Engine, the other matches and the rest of the computer.

Both settings accept 0 to switch the guard off. The cap is a no-op outside Windows.
"""

from __future__ import annotations

import logging
import os
import sys

import psutil

from deepdeck_learner import job_objects

logger = logging.getLogger(__name__)

MIB = 1024 * 1024
DEFAULT_RESERVE_MB = 4096
DEFAULT_MATCH_LIMIT_MB = 3072


def _setting_mb(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def memory_reserve_bytes() -> int:
    return _setting_mb("DEEPDECK_MEMORY_RESERVE_MB", DEFAULT_RESERVE_MB) * MIB


def match_memory_limit_bytes() -> int:
    return _setting_mb("DEEPDECK_MATCH_MEMORY_LIMIT_MB", DEFAULT_MATCH_LIMIT_MB) * MIB


def available_memory_bytes() -> int:
    return int(psutil.virtual_memory().available)


def admits_another_match() -> bool:
    """Whether the machine has room for one more match beside those already playing."""
    reserve = memory_reserve_bytes()
    return reserve == 0 or available_memory_bytes() >= reserve


def cap_process_memory(pid: int, limit_bytes: int | None = None) -> bool:
    """Cap the memory each process of `pid`'s tree may commit; True when the cap holds.

    The job object outlives this call: Windows keeps it while a process belongs to it, and
    the children a match starts join it too. Nothing kills the process when the Learner
    restarts, so durable games survive an app restart as before.
    """
    limit = match_memory_limit_bytes() if limit_bytes is None else limit_bytes
    if sys.platform != "win32" or limit <= 0:
        return False
    try:
        return _assign_to_capped_job(pid, limit)
    except OSError as error:
        logger.warning("Could not cap the memory of process %s: %s", pid, error)
        return False


def _assign_to_capped_job(pid: int, limit: int) -> bool:
    job = job_objects.create_job(job_objects.JOB_OBJECT_LIMIT_PROCESS_MEMORY, limit)
    try:
        job_objects.assign_to_job(job, pid)
        return True
    finally:
        # No kill-on-close here: the process keeps the job alive, and a Learner restart
        # must not end durable games.
        job_objects.close_handle(job)
