"""What an Engine session view says went wrong: a match that stopped, or a gap the Engine recovered from.

The Engine restores the turn it could not play and refuses the action it could not carry out; the match goes
on. Neither is the match's error, and neither may go unseen: the match's report names both.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MAX_REPORTED_REFUSALS = 100


def engine_error(view: Mapping[str, Any]) -> str | None:
    """The error of a match the Engine could not finish. One it recovered from, by playing the turn again, is not
    the match's: an Engine without `recoveredError` still reports it as `error` beside the winner."""
    match_state = view.get("matchState")
    won = isinstance(match_state, Mapping) and match_state.get("winnerPlayerId")
    return str(view["error"]) if view.get("error") and not won else None


def recovered_error(view: Mapping[str, Any]) -> str | None:
    """The last instruction the Engine failed and recovered from: a gap to look at, not a lost match."""
    error = view.get("recoveredError") or (None if engine_error(view) else view.get("error"))
    return str(error)[:2000] if error else None


def session_failure(view: Mapping[str, Any]) -> str | None:
    """The error that stopped a session being played. With a decision pending, the turn was restored and the
    match goes on."""
    return None if view.get("decision") else engine_error(view)


class RefusedActions:
    """The actions the Engine could not carry out and refused, over every game of a match.

    The Engine logs each one as an `actionRefused` event of its game; `recoveredError` names only the last.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[int, int], dict[str, Any]] = {}

    def observe(self, view: Mapping[str, Any]) -> None:
        state = view.get("state")
        events = state.get("events") if isinstance(state, Mapping) else None
        match_state = view.get("matchState")
        game = int(
            (match_state.get("gameNumber") if isinstance(match_state, Mapping) else None) or 1
        )
        for event in events or ():
            if not isinstance(event, Mapping) or event.get("kind") != "actionRefused":
                continue
            detail = event.get("detail")
            detail = detail if isinstance(detail, Mapping) else {}
            self._seen.setdefault(
                (game, int(event.get("sequence") or 0)),
                {
                    "gameNumber": game,
                    "turnNumber": event.get("turnNumber"),
                    "playerId": event.get("playerId"),
                    "action": str(detail.get("label") or "")[:200],
                    "reason": str(detail.get("reason") or "")[:500],
                },
            )

    def report(self) -> dict[str, Any]:
        """The report's fields: how many, and the first of them."""
        refused = [dict(self._seen[key]) for key in sorted(self._seen)]
        return {
            "refusedActionCount": len(refused),
            "refusedActions": refused[:MAX_REPORTED_REFUSALS],
        }
