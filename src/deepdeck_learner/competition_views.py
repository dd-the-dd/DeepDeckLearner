"""What the competition page reads, one part at a time.

A 100-player event weighs hundreds of kilobytes, most of it matches nobody has on screen.
The page follows one small answer (`overview`) and reads the rest (entrants, standings, one
round, the bracket) only when it is open and its version, given by the overview, has changed.
Nothing here changes a competition.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from .commander_season import SCHEDULE_VERSION
from .competitions import (
    CUT_TYPES,
    GAMES_PER_MATCH,
    PLAYOFF_STAGES,
    qualification,
    qualifying_stage,
    standings,
    withdrawn,
)

WAITING = {"ready", "pending"}
LIVE = {"playing", "dispatching"}
OVER = {"done", "bye", "skipped"}
_THINKING = re.compile(r"-(\d+(?:\.\d+)?)s$")


def version(value: Any) -> str:
    """A short fingerprint: equal answers have equal versions, also after a restart."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.blake2b(text.encode(), digest_size=8).hexdigest()


def card(c: dict[str, Any]) -> dict[str, Any]:
    """One line of the list of competitions."""
    winner = next((p["name"] for p in c["entrants"] if p["id"] == c.get("champion")), None)
    done = [m for m in c["matches"] if m["status"] == "done"]
    return {
        "id": c["id"],
        "name": c["name"],
        "type": c["type"],
        "format": c["format"],
        "status": c["status"],
        "createdAt": c["createdAt"],
        "error": c.get("error"),
        "entrantCount": len(c["entrants"]),
        "encounters": len(done),
        "matchesPlayed": sum(
            len(m["seriesGames"]) if "seriesGames" in m else int(m["status"] == "done")
            for m in c["matches"]
        ),
        "winnerName": winner,
        "winnerEnglishName": next(
            (
                (p.get("persona") or {}).get("englishName")
                for p in c["entrants"]
                if p["id"] == c.get("champion")
            ),
            None,
        ),
    }


def _rounds(c: dict[str, Any]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for m in c["matches"]:
        grouped.setdefault((m["stage"], m["round"]), []).append(m)
    return [
        {
            "stage": stage,
            "round": number,
            # A bye is not a match to play, and a skipped reset final never will be.
            "total": sum(m["status"] not in {"bye", "skipped"} for m in matches),
            "done": sum(m["status"] == "done" for m in matches),
            "playing": sum(m["status"] in LIVE for m in matches),
            "waiting": sum(m["status"] in WAITING for m in matches),
            "errors": sum(m["status"] == "error" for m in matches),
            "byes": sum(m["status"] == "bye" for m in matches),
            "version": version(matches),
        }
        for (stage, number), matches in grouped.items()
    ]


def _planned_rounds(c: dict[str, Any], stage: str) -> int | None:
    """How many rounds a stage has in all; None when it depends on the results."""
    drawn = max((m["round"] for m in c["matches"] if m["stage"] == stage), default=0)
    if stage == "loss_limit":
        return None
    if stage == "swiss" or (
        stage == "season"
        and c["format"] != "commander"
        and c["parameters"].get("seasonScheduleVersion") != SCHEDULE_VERSION
    ):
        return max(drawn, int(c["parameters"].get("rounds") or 0))
    if stage == "winners" and c["type"] != "double":
        if c["format"] == "commander":
            return drawn if c["status"] == "completed" or c.get("finalMatch") else None
        size = len(c.get("playoffSeeds") or c["entrants"])
        return max(drawn, math.ceil(math.log2(size)) if size > 1 else 0)
    return drawn or None


def _playoffs(c: dict[str, Any]) -> dict[str, Any] | None:
    """The bracket's kind and size, from the event's own rules."""
    parameters = c["parameters"]
    if c["type"] == "groups_cut":
        size = len(c.get("groups", [])) * int(parameters["qualifiersPerGroup"])
    elif c["type"] in CUT_TYPES:
        size = int(parameters["cut"])
    elif c["type"] in {"single", "double"}:
        size = len(c["entrants"])
    else:
        return None
    wins = int(parameters.get("playoffWins") or 1)
    return {
        "size": len(c.get("playoffSeeds") or []) or size,
        "elimination": "double" if c["type"] == "double" else "single",
        "bestOf": wins * 2 - 1,
        "started": any(m["stage"] in PLAYOFF_STAGES for m in c["matches"]),
    }


def _thinking_seconds(c: dict[str, Any]) -> list[float]:
    """The time limits per decision of the entrants whose playbook has one."""
    found = {
        float(match[1])
        for p in c["entrants"]
        if isinstance(p.get("playbook"), str) and (match := _THINKING.search(p["playbook"]))
    }
    return sorted(found)


def overview(c: dict[str, Any]) -> dict[str, Any]:
    """The header, the live matches and those in error, with a version for every other part."""
    rounds = _rounds(c)
    current = next((r for r in rounds if r["done"] < r["total"]), rounds[-1] if rounds else None)
    live = [m for m in c["matches"] if m["status"] in LIVE]
    errors = [m for m in c["matches"] if m["status"] == "error"]
    shown = {p for m in live + errors for p in m["players"] if p} | {c.get("champion")}
    results = [
        [m["id"], m["status"], m["players"], m["winner"], m.get("score"), m.get("cancelled")]
        for m in c["matches"]
        if m["status"] in {"done", "bye"}
    ]
    playoffs = [m for m in c["matches"] if m["stage"] in PLAYOFF_STAGES]
    return {
        **{
            key: c.get(key)
            for key in (
                "id",
                "name",
                "type",
                "format",
                "status",
                "createdAt",
                "parameters",
                "playSettings",
                "champion",
                "activeJobId",
                "error",
            )
        },
        "parallelMatches": c.get("parallelMatches") or 1,
        "entrantCount": len(c["entrants"]),
        "disqualifiedCount": len(withdrawn(c)),
        "hasHumans": any(p.get("kind") == "human" for p in c["entrants"]),
        "hasTranslations": any(
            (p.get("persona") or {}).get("englishName") not in {None, p["name"]}
            for p in c["entrants"]
        ),
        "encounters": sum(r["done"] for r in rounds),
        "gamesPerMatch": GAMES_PER_MATCH[c["format"]][1],
        "thinkingSeconds": _thinking_seconds(c),
        "rounds": rounds,
        "plannedRounds": {
            stage: _planned_rounds(c, stage) for stage in dict.fromkeys(r["stage"] for r in rounds)
        },
        "currentRound": {"stage": current["stage"], "round": current["round"]} if current else None,
        "playoffs": _playoffs(c),
        "liveMatches": live,
        "errorMatches": errors,
        "people": [p for p in c["entrants"] if p["id"] in shown],
        "versions": {
            "entrants": version(c["entrants"]),
            "standings": version([results, sorted(withdrawn(c))]),
            "bracket": version([playoffs, results, sorted(withdrawn(c)), c["status"]]),
        },
    }


def standings_view(c: dict[str, Any]) -> dict[str, Any]:
    cut = c["type"] in CUT_TYPES and c["type"] != "groups_cut"
    return {
        "standings": standings(c),
        # Everybody, by the matches that decide who reaches the playoffs: the cut is a line in it.
        "seedStandings": standings(c, qualifying_stage(c["type"])) if cut else [],
        "qualifyingStandings": qualification(c) if c["type"] in CUT_TYPES else [],
        "groupStandings": [
            {**g, "standings": standings(c, "groups", group=g["id"])} for g in c.get("groups", [])
        ],
    }
