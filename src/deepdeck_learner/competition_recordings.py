"""Recover a missing attempt link from its owned batch, never from exception text."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


@lru_cache(maxsize=128)
def _header_metadata(
    path: Path, _mtime: int, _size: int, event: str, match: str, batch: str, replay: str
) -> str | None:
    """The owned replay's metadata as JSON text (immutable for the cache), else None."""
    # Our writer puts id/metadata before frames. Bound the read rather than
    # expanding a potentially huge recording on each history poll. Other file
    # layouts are left unresolved, never guessed from a matching filename.
    try:
        with path.open(encoding="utf-8") as stream:
            text = stream.read(65_536)
        decoder = json.JSONDecoder()
        cursor = len(text) - len(text.lstrip())
        if text[cursor : cursor + 1] != "{":
            return None
        cursor += 1
        header = {}
        while cursor < len(text):
            while cursor < len(text) and text[cursor] in " \r\n\t,":
                cursor += 1
            key, cursor = decoder.raw_decode(text, cursor)
            if not isinstance(key, str):
                return None
            while cursor < len(text) and text[cursor].isspace():
                cursor += 1
            if text[cursor : cursor + 1] != ":":
                return None
            cursor += 1
            while cursor < len(text) and text[cursor].isspace():
                cursor += 1
            value, cursor = decoder.raw_decode(text, cursor)
            header[key] = value
            if key == "metadata":
                owned = (
                    header.get("schemaVersion") == "deepdeck-replay/v1"
                    and header.get("id") == replay
                    and isinstance(value, dict)
                    and value.get("competitionId") == event
                    and value.get("competitionMatchId") == match
                    and value.get("batchId") == batch
                )
                return json.dumps(value) if owned else None
    except (OSError, ValueError, UnicodeError, RuntimeError):
        pass
    return None


FINISHED_JOB_STATUSES = frozenset({"completed", "failed", "stopped"})
_recovered: dict[tuple[str, str, str, str], str | None] = {}
"""Lookups of finished jobs, which never change: every competition read repeated them."""


def recover_attempt_recording(
    root: Path, event_id: str, match_id: str, job: dict[str, Any] | None
) -> str | None:
    key = (str(root), event_id, match_id, str((job or {}).get("id")))
    finished = job is not None and job.get("status") in FINISHED_JOB_STATUSES
    if finished and key in _recovered:
        return _recovered[key]
    found = _owned_recording(root, event_id, match_id, job)
    recording = found[0] if found else None
    if finished:
        _recovered[key] = recording
    return recording


def recover_completed_result(
    root: Path, event_id: str, match_id: str, job: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The result of a match whose game ended before its worker was stopped.

    The worker saves the replay of a finished game before it reports progress.
    If it is stopped in between (for example when the player leaves the table
    right after winning), the replay is the only record of the outcome. Only an
    owned, naturally completed recording with a decided match counts.
    """
    found = _owned_recording(root, event_id, match_id, job)
    if not found:
        return None
    replay, metadata = found
    match_state = metadata.get("matchState")
    winner = (metadata.get("outcome") or {}).get("winner")
    if (
        metadata.get("gameStatus") not in {"complete", "completed", "gameOver"}
        or metadata.get("captureError")
        or not isinstance(winner, str)
        or not isinstance(match_state, dict)
        or match_state.get("winnerPlayerId") != winner
    ):
        return None
    result: dict[str, Any] = {
        "winner": winner,
        "replayId": replay,
        "winsByPlayerId": match_state.get("winsByPlayerId"),
        "decks": metadata.get("decks", []),
        "deckNames": metadata.get("deckNames", []),
        "seed": metadata.get("seed"),
    }
    return result


def _owned_recording(
    root: Path, event_id: str, match_id: str, job: dict[str, Any] | None
) -> tuple[str, dict[str, Any]] | None:
    if not job or job.get("kind") not in {"playtest.batch", "playtest.table"}:
        return None
    raw = job.get("artifact_path")
    if not isinstance(raw, str) or not raw:
        return None
    # Resolve the data folder itself: it may be a link to the real data.
    data = (root / ".deepdeck").resolve()
    try:
        artifact = Path(raw).resolve()
        if artifact.parent != data / "batches" or not _ID.fullmatch(artifact.name):
            return None
        spec_path = (artifact / "batch-spec.json").resolve()
        if spec_path.parent != artifact:
            return None
        with spec_path.open(encoding="utf-8") as stream:
            text = stream.read(2 * 1024**2 + 1)
        if len(text) > 2 * 1024**2:
            return None
        spec = json.loads(text)
        if (
            not isinstance(spec, dict)
            or spec.get("id") != artifact.name
            or spec.get("competitionId") != event_id
            or spec.get("competitionMatchId") != match_id
            or (spec.get("games") != 1 and not spec.get("series"))
        ):
            return None
        seats = spec.get("seats")
        if not isinstance(seats, list) or not seats or not all(isinstance(s, dict) for s in seats):
            return None
        agents = [s.get("agentId") for s in seats if s.get("kind") != "human"]
        if any(not isinstance(key, str) or not _ID.fullmatch(key) for key in agents):
            return None
        collections = [data / "agents" / key for key in agents]
        if not collections:
            collections = [data / "local-tables"]
        # In a series, the game after those the worker reported.
        completed = (job.get("details") or {}).get("completed") if spec.get("series") else 0
        replay = f"batch-{artifact.name}-{(completed if type(completed) is int else 0) + 1:04d}"
        for collection in collections:
            for directory in ("saved-replays", "replays"):
                path = (collection / directory / f"{replay}.json").resolve()
                if not path.is_relative_to(data) or not path.is_file():
                    continue
                stat = path.stat()
                metadata = _header_metadata(
                    path, stat.st_mtime_ns, stat.st_size, event_id, match_id, artifact.name, replay
                )
                if metadata is not None:
                    return replay, json.loads(metadata)
    except (OSError, ValueError, UnicodeError, RuntimeError):
        pass
    return None
