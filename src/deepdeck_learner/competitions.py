"""Durable local AI tournaments. Scheduling is independent of Engine execution.

These are recreational tournaments, not a certified WER/EventLink Swiss pairing
implementation. Swiss minimizes repeats, then score gaps using blossom matching.
"""

from __future__ import annotations

import builtins
import copy
import json
import logging
import math
import os
import random
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import networkx as nx  # type: ignore[import-untyped]

from . import deck_legality
from .commander_season import SCHEDULE_VERSION, required_match_step, season_tables
from .database import connect
from .local_seats import competition_player_id, local_player_ids
from .memory_guard import admits_another_match
from .play_settings import (
    DEFAULT_MATCH_TIMEOUT_SECONDS,
    PLAYBOOK_FORMATS,
    local_play_settings,
    match_timeout,
    playbook_field,
    playbook_suffix,
    playbook_variant,
    with_playbook_suffix,
)

FORMATS = {
    "single",
    "double",
    "round_robin",
    "round_robin_cut",
    "swiss",
    "swiss_cut",
    "loss_limit",
    "groups_cut",
    "random_season",
    "random_season_cut",
}
# Qualifying phase, then a single-elimination bracket seeded from its standings.
CUT_TYPES = {"round_robin_cut", "swiss_cut", "groups_cut", "random_season_cut"}
PLAYOFF_STAGES = {"winners", "losers", "final"}
# Matches the organizer can still end without playing them out.
UNDECIDED = {"ready", "playing", "dispatching", "error"}
# Matches of an AI-only event that may play at the same time. Each match is a
# separate worker process; the Engine runs one thread per game session.
DEFAULT_PARALLEL_MATCHES = 4
MAX_PARALLEL_MATCHES = 8
# Rough duration of one match when no local result has been stored yet. A
# Legacy match is a best-of-three; a Commander match is one four-player game and an
# Open match one duel (see `formats`).
DEFAULT_MATCH_SECONDS = {"legacy": 150, "commander": 300, "open": 75}
GAMES_PER_MATCH = {"legacy": (2, 3), "commander": (1, 1), "open": (1, 1)}
RECENT_MATCHES = 50
# Waiting for a busy database instead of failing the scheduler at once.
DATABASE_TIMEOUT_SECONDS = 30

logger = logging.getLogger(__name__)

# What a worker leaves behind when it reached its memory cap (`memory_guard`) or the computer had none left.
MEMORY_FAILURE = re.compile(
    r"MemoryError|can't start new thread|Unable to allocate|memory allocation of \d+ bytes failed|bad_alloc"
)
MEMORY_EXIT_CODES = {0xC0000017, 0xC000012D}
OUT_OF_MEMORY = "This match ran out of memory and was stopped: nobody won or lost it."


# How Python frames the lines of an exception group: `  | MemoryError`, `    +------------------------------------`.
TRACEBACK_FRAME = re.compile(r"^[\s|]*(?:\+-[-+\s\d.]*)?")
RAISED = re.compile(r"^(?!(?:Base)?ExceptionGroup)[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Timeout)(?::|$)")
FAILURE_TAIL = 200


def failure_reason(logs: list[Any]) -> tuple[str, bool]:
    """Why a worker stopped, in one line of its log, and whether it had no memory left. The last line says it, except
    when it ends the frame of an exception group: then the last error raised in it does."""
    lines = [TRACEBACK_FRAME.sub("", str(line)).strip() for line in logs[-FAILURE_TAIL:]]
    starved = next((line for line in reversed(lines) if MEMORY_FAILURE.search(line)), None)
    if starved is not None:
        return starved, True
    if lines[-1]:
        return str(logs[-1]), False
    raised = next((line for line in reversed(lines) if RAISED.search(line)), None)
    return raised or next((line for line in reversed(lines) if line), "The local match stopped without a reason."), False


def out_of_memory(match: dict[str, Any]) -> bool:
    """Whether this match failed because its worker had no memory left. Playing it again would most
    likely fail the same way, so only the organizer decides to (`CompetitionService.retry_match`)."""
    attempts = match.get("attempts") or []
    error = str(attempts[-1].get("error") or "") if attempts else ""
    return match["status"] == "error" and (error.startswith(OUT_OF_MEMORY) or bool(MEMORY_FAILURE.search(error)))


def awaited_decision(c: dict[str, Any]) -> str | None:
    """What the organizer must decide before the event can go on: matches that ran out of memory, once
    nothing else can be played."""
    stuck = [m for m in c["matches"] if out_of_memory(m)]
    if not stuck or any(m["status"] in {"ready", "playing", "dispatching"} for m in c["matches"]):
        return None
    names = {p["id"]: str(p["name"]) for p in c["entrants"]}
    titles = "; ".join(" vs ".join(names.get(p, "?") for p in m["players"] if p) for m in stuck)
    ways = (
        "retry it, or give the win to the player who advances"
        if any(m["stage"] in PLAYOFF_STAGES for m in stuck)
        else "retry it, end it with or without a result, or disqualify a player"
    )
    return f"The other matches are played, but this one ran out of memory: {titles}. Under Needs attention, {ways}; then resume."


class CompetitionInUse(ValueError):
    """The competition cannot be deleted now without an explicit force."""


def machine_parallel_matches() -> int:
    """Keep half of the processor cores for the Engine and the application."""
    return max(1, (os.cpu_count() or 2) // 2)


def parallel_match_limit(c: dict[str, Any]) -> int:
    if any(p.get("kind") == "human" for p in c.get("entrants", [])):
        return 1
    return max(1, min(int(c.get("parallelMatches", 1)), machine_parallel_matches()))


def active_jobs(c: dict[str, Any]) -> list[dict[str, str]]:
    jobs = c.get("activeJobs")
    if isinstance(jobs, list) and jobs:
        return [dict(job) for job in jobs]
    # Events saved before parallel dispatch tracked one active match.
    if c.get("activeJobId"):
        return [{"jobId": c["activeJobId"], "matchId": c["activeMatchId"]}]
    return []


def set_active_jobs(c: dict[str, Any], jobs: list[dict[str, str]]) -> None:
    c["activeJobs"] = jobs
    # The first active match stays addressable through the original fields.
    c.update(
        activeJobId=jobs[0]["jobId"] if jobs else None,
        activeMatchId=jobs[0]["matchId"] if jobs else None,
    )


def playoff_seed(c: dict[str, Any], player: str) -> int:
    seeds = c.get("playoffSeeds", [])
    if player in seeds:
        return int(seeds.index(player)) + 1
    return int(next(p["seed"] for p in c["entrants"] if p["id"] == player))


def start_playoffs(c: dict[str, Any], players: list[str], *, double: bool = False) -> None:
    if c["format"] == "commander":
        c["reseedingPlayoffs"] = True
        tables = len(players) // 4
        groups: list[list[str]] = [[] for _ in range(tables)]
        for i, player in enumerate(players):
            row, column = divmod(i, tables)
            groups[column if row % 2 == 0 else tables - 1 - column].append(player)
        for group in groups:
            key = add_match(c, "winners", 1, group)
            if tables == 1:
                c["finalMatch"] = key
        return
    if not c["parameters"].get("reseed", False) or double:
        elimination(c, players, double=double)
        return
    c["reseedingPlayoffs"] = True
    size = 1 << (len(players) - 1).bit_length()
    slots = [players[s - 1] if s <= len(players) else None for s in seeded_slots(size)]
    for i in range(0, size, 2):
        match_id = add_match(c, "winners", 1, slots[i : i + 2])
        if size == 2:
            c["finalMatch"] = match_id


def withdrawn(c: dict[str, Any]) -> set[str]:
    """Entrants the organizer disqualified."""
    return {p["id"] for p in c["entrants"] if p.get("disqualified")}


def settle_without_playing(c: dict[str, Any], match: dict[str, Any], winner: str | None) -> None:
    """Decide a match nobody finishes: a forfeit win, or no result at all.

    No game score is invented. Without a winner the match counts for nobody.
    """
    match.update(
        status="done",
        winner=winner,
        loser=next((p for p in match["players"] if p and p != winner), None)
        if winner and len(match["players"]) == 2
        else None,
        score=None,
        finishedAt=now(),
        **({"forfeit": True} if winner else {"cancelled": True}),
    )


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def integer(value: Any, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label}: choose a whole number between {low} and {high}.")
    return int(value)


def seeded_slots(count: int) -> list[int]:
    slots = [1, 2]
    while len(slots) < count:
        size = len(slots) * 2
        slots = [item for seed in slots for item in (seed, size + 1 - seed)]
    return slots


def add_match(c: dict[str, Any], stage: str, round_no: int, sources: list[Any]) -> str:
    match_id = f"m{len(c['matches']) + 1}"
    c["matches"].append(
        {
            "id": match_id,
            "stage": stage,
            "round": round_no,
            "sources": sources,
            "players": [],
            "status": "pending",
            "attempts": [],
            "winner": None,
            "loser": None,
            "score": None,
            "replayId": None,
        }
    )
    return match_id


def ref(match_id: str, outcome: str = "winner") -> dict[str, str]:
    return {"match": match_id, "outcome": outcome}


def elimination(c: dict[str, Any], players: list[str], *, double: bool = False) -> None:
    size = 1 << (len(players) - 1).bit_length()
    slots: list[Any] = [players[s - 1] if s <= len(players) else None for s in seeded_slots(size)]
    winners: list[list[str]] = []
    round_no = 1
    while len(slots) > 1:
        matches = [
            add_match(c, "winners", round_no, slots[i : i + 2]) for i in range(0, len(slots), 2)
        ]
        winners.append(matches)
        slots = [ref(match_id) for match_id in matches]
        round_no += 1
    if not double:
        c["finalMatch"] = winners[-1][0]
        return
    # Lower bracket alternates consolidation and insertion of upper losers.
    lower: list[str] = []
    if len(winners) > 1:
        lower = [
            add_match(c, "losers", 1, [ref(a, "loser"), ref(b, "loser")])
            for a, b in zip(winners[0][::2], winners[0][1::2], strict=False)
        ]
        for wr in range(1, len(winners)):
            incoming = list(reversed(winners[wr]))
            lower = [
                add_match(c, "losers", 2 * wr, [ref(a), ref(b, "loser")])
                for a, b in zip(lower, incoming, strict=False)
            ]
            if len(lower) > 1:
                lower = [
                    add_match(c, "losers", 2 * wr + 1, [ref(a), ref(b)])
                    for a, b in zip(lower[::2], lower[1::2], strict=False)
                ]
    upper = winners[-1][0]
    lower_source = ref(lower[0]) if lower else ref(upper, "loser")
    first = add_match(c, "final", 1, [ref(upper), lower_source])
    reset = add_match(c, "final", 2, [ref(upper), lower_source])
    c["matches"][-1]["resetAfter"] = first
    c["finalMatch"] = reset


def round_robin(c: dict[str, Any], players: list[str], *, group: str | None = None) -> None:
    if c["format"] == "commander":
        for leg in range(c["parameters"]["legs"]):
            key = add_match(c, "groups", leg + 1, players)
            next(m for m in c["matches"] if m["id"] == key)["group"] = group
        return
    ring: list[Any] = list(players)
    if len(ring) % 2:
        ring.append(None)
    for leg in range(c["parameters"]["legs"]):
        for r in range(len(ring) - 1):
            for i in range(len(ring) // 2):
                pair = [ring[i], ring[-i - 1]]
                if (r + leg + i) % 2:
                    pair.reverse()
                match_id = add_match(
                    c, "groups" if group else "round_robin", leg * (len(ring) - 1) + r + 1, pair
                )
                if group:
                    next(m for m in c["matches"] if m["id"] == match_id)["group"] = group
            ring = [ring[0], ring[-1], *ring[1:-1]]


def tiebreak_key(c: dict[str, Any], row: dict[str, Any], gwp: float) -> tuple[Any, ...]:
    if c.get("parameters", {}).get("officialTiebreakers", False):
        return (-row["points"], -row["omw"], -max(0.33, gwp), -row["ogw"], row["seed"])
    return (-row["points"], -gwp, -row["omw"], -row["ogw"], row["seed"])


def standings(
    c: dict[str, Any], stage: str | None = None, *, group: str | None = None
) -> list[dict[str, Any]]:
    group_players = next((g["players"] for g in c.get("groups", []) if g["id"] == group), None)
    rows = {
        p["id"]: {
            "id": p["id"],
            "name": p["name"],
            "seed": p["seed"],
            "played": 0,
            "wins": 0,
            "losses": 0,
            "draws": 0,
            "byes": 0,
            "points": 0,
            "gameWins": 0,
            "gameLosses": 0,
            "opponents": [],
        }
        for p in c["entrants"]
        if group_players is None or p["id"] in group_players
    }
    for m in c["matches"]:
        if (
            m["status"] not in {"done", "bye"}
            or (stage and m["stage"] != stage)
            or (group and m.get("group") != group)
            or m.get("cancelled")
        ):
            continue
        players = [p for p in m["players"] if p]
        # Empty bracket cells and skipped reset finals are not tournament byes.
        if len(players) == 1:
            if m["stage"] in {"round_robin", "swiss", "loss_limit", "groups", "season"}:
                row = rows[players[0]]
                row["byes"] += 1
                row["points"] += 3
            continue
        if len(players) < 2:
            continue
        for index, player in enumerate(players):
            row = rows[player]
            row["played"] += 1
            row["opponents"].extend(p for p in players if p != player)
            result = "draws" if not m["winner"] else "wins" if m["winner"] == player else "losses"
            row[result] += 1
            row["points"] += 3 if result == "wins" else 1 if result == "draws" else 0
            if m.get("score") is not None:
                row["gameWins"] += m["score"][index]
                row["gameLosses"] += sum(value for i, value in enumerate(m["score"]) if i != index)
    # Official Magic tournament rules floor every match- and game-win % at 33%
    # in tiebreakers and rank opponents' match-win % before game-win %. By
    # default the real percentages are used and game-win % comes first.
    official = bool(c.get("parameters", {}).get("officialTiebreakers", False))
    floor = 0.33 if official else 0.0
    for row in rows.values():
        played = row["played"] + row["byes"]
        row["mwp"] = max(floor, row["points"] / (3 * played)) if played else floor
        bye_game_wins = GAMES_PER_MATCH[c["format"]][0]
        gw, gl = row["gameWins"] + bye_game_wins * row["byes"], row["gameLosses"]
        # The entrant's own game-win % is shown and ranked as played; the 33%
        # floor only applies when it feeds an opponent's tiebreaker.
        row["gwp"] = gw / (gw + gl) if gw + gl else 0.0
    ranked_gwp = {key: max(floor, row["gwp"]) for key, row in rows.items()}
    for row in rows.values():
        opponents = row.pop("opponents")
        row["omw"] = sum(rows[p]["mwp"] for p in opponents) / len(opponents) if opponents else floor
        row["ogw"] = sum(ranked_gwp[p] for p in opponents) / len(opponents) if opponents else floor
    out = withdrawn(c)
    ranked_rows = sorted(
        rows.values(), key=lambda r: (r["id"] in out, *tiebreak_key(c, r, ranked_gwp[r["id"]]))
    )
    for rank, row in enumerate(ranked_rows, 1):
        row["rank"] = rank
    return ranked_rows


def qualifying_stage(kind: str) -> str:
    """The stage whose standings seed the playoffs of a "… → playoffs" competition."""
    if kind.startswith("random_season"):
        return "season"
    return "swiss" if kind == "swiss_cut" else "round_robin"


def qualification(c: dict[str, Any]) -> list[dict[str, Any]]:
    out = withdrawn(c)
    if c["type"] == "groups_cut":
        rows = []
        for group in c["groups"]:
            table = [r for r in standings(c, "groups", group=group["id"]) if r["id"] not in out]
            for row in table[: c["parameters"]["qualifiersPerGroup"]]:
                rows.append({**row, "group": group["name"], "groupRank": row["rank"]})
        rows.sort(key=lambda r: (r["groupRank"], -r["mwp"], *tiebreak_key(c, r, r["gwp"])[1:]))
        return [{**row, "rank": i} for i, row in enumerate(rows, 1)]
    table = [r for r in standings(c, qualifying_stage(c["type"])) if r["id"] not in out]
    return table[: c["parameters"]["cut"]]


def random_season_round(c: dict[str, Any], players: list[str], number: int) -> None:
    """Random pairings independent of score; minimize repeats and balance byes."""
    rng = random.Random(c["playSettings"]["firstSeed"] + number * 104729)
    pool = list(players)
    rng.shuffle(pool)
    if c["format"] == "commander":
        previous_tables = [set(m["players"]) for m in c["matches"] if m["stage"] == "season"]
        while pool:
            commander_table = [pool.pop()]
            while len(commander_table) < 4:
                candidate = min(
                    pool,
                    key=lambda p: sum(
                        p in old and q in old for old in previous_tables for q in commander_table
                    ),
                )
                commander_table.append(candidate)
                pool.remove(candidate)
            add_match(c, "season", number, commander_table)
        return
    table = {r["id"]: r for r in standings(c, "season")}
    if len(pool) % 2:
        bye = min(pool, key=lambda p: table[p]["byes"])
        add_match(c, "season", number, [bye, None])
        pool.remove(bye)
    previous: dict[frozenset[str], int] = {}
    for m in c["matches"]:
        if m["stage"] == "season" and m["status"] == "done":
            key = frozenset(m["players"])
            previous[key] = previous.get(key, 0) + 1
    graph = nx.Graph()
    graph.add_nodes_from(pool)
    for i, a in enumerate(pool):
        for b in pool[i + 1 :]:
            weight = previous.get(frozenset((a, b)), 0) * (len(pool) + 1) * 1000001
            graph.add_edge(a, b, weight=weight + rng.randrange(1000000))
    pairs = sorted(
        (sorted(pair, key=pool.index) for pair in nx.min_weight_matching(graph)),
        key=lambda pair: pool.index(pair[0]),
    )
    for pair in pairs:
        match_key = add_match(c, "season", number, pair)
        if previous.get(frozenset(pair)):
            next(m for m in c["matches"] if m["id"] == match_key)["rematch"] = True


def paired_round(c: dict[str, Any], stage: str, players: list[str], number: int) -> None:
    table = {r["id"]: r for r in standings(c, stage)}
    ranked = sorted(players, key=lambda p: (-(table[p]["points"]), table[p]["seed"]))
    if len(ranked) % 2:
        bye = min(ranked, key=lambda p: (table[p]["byes"], table[p]["points"], -table[p]["seed"]))
        add_match(c, stage, number, [bye, None])
        ranked.remove(bye)
    graph = nx.Graph()
    graph.add_nodes_from(ranked)
    previous: dict[frozenset[str], int] = {}
    for m in c["matches"]:
        if m["stage"] == stage and m["status"] == "done":
            key = frozenset(m["players"])
            previous[key] = previous.get(key, 0) + 1
    # Integer weights: minimizing repeat count dominates every score-gap cost.
    scale = (len(ranked) + 1) ** 3
    repeat_cost = scale * (3 * max(1, number) + 2) * (len(ranked) + 1)
    for i, a in enumerate(ranked):
        for j, b in enumerate(ranked[i + 1 :], i + 1):
            weight = previous.get(frozenset((a, b)), 0) * repeat_cost
            weight += abs(table[a]["points"] - table[b]["points"]) * scale + abs(i - j)
            graph.add_edge(a, b, weight=weight)
    pairs = sorted(
        (sorted(pair, key=ranked.index) for pair in nx.min_weight_matching(graph)),
        key=lambda pair: ranked.index(pair[0]),
    )
    for pair in pairs:
        match_id = add_match(c, stage, number, pair)
        if previous.get(frozenset(pair)):
            next(m for m in c["matches"] if m["id"] == match_id)["rematch"] = True


def create_competition(payload: dict[str, Any]) -> dict[str, Any]:
    kind = payload.get("type", "single")
    if not isinstance(kind, str) or kind not in FORMATS:
        raise ValueError("Choose a supported competition format.")
    game_format = payload.get("format", "legacy")
    if game_format not in GAMES_PER_MATCH:
        raise ValueError("Choose Legacy, Commander or Open.")
    raw = payload.get("entrants")
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError("Add at least two entrants.")
    humans = sum(isinstance(p, dict) and p.get("kind") == "human" for p in raw)
    settings = local_play_settings(
        payload, seats=4 if game_format == "commander" else 2, has_human=humans > 0
    )
    entrants: list[dict[str, Any]] = []
    for i, p in enumerate(raw, 1):
        if not isinstance(p, dict) or p.get("kind", "agent") not in {"agent", "human"}:
            raise ValueError("Choose a player or an AI for each entrant.")
        human = p.get("kind") == "human"
        if not human and (not isinstance(p.get("agent_id"), str) or not p["agent_id"]):
            raise ValueError("Choose an AI agent, or a random one, for each entrant.")
        random_agent = not human and p["agent_id"] == "random"
        if random_agent and p.get("deck_id") not in (None, "", "random"):
            raise ValueError("A random agent also plays a random deck among its mastered decks.")
        if human and (
            not isinstance(p.get("deck_id"), str) or not p["deck_id"] or p["deck_id"] == "random"
        ):
            raise ValueError("Choose a local or imported deck for the player.")
        entrant_name = str(p.get("name") or f"Entrant {i}")[:100].strip() or f"Entrant {i}"
        if human and not entrant_name.isprintable():
            raise ValueError("Choose a single-line name for each local player.")
        # "<pilot> · Playbook": the same agent steered by its deck's shared playbook, as on a
        # table ("· Playbook v2" adds the cast scorer). It may enter next to its plain pilot and
        # its other variant, so its name always shows the variant.
        # A random agent draws its own Playbook variant, if any, when the competition starts.
        variant = None if human or random_agent else playbook_variant(p.get("playbook"))
        if variant and game_format not in PLAYBOOK_FORMATS:
            raise ValueError("The Playbook variant is only available in Legacy, Commander and Open.")
        entrant_name = with_playbook_suffix(entrant_name, variant)
        entrants.append(
            {
                "id": f"p{i}",
                "name": entrant_name,
                "kind": "human" if human else "agent",
                "agent_id": "local-player" if human else p["agent_id"],
                "deck_id": str(p.get("deck_id") or "random"),
                **playbook_field(variant),
            }
        )
    if payload.get("seeding", "random") not in ("random", "registration"):
        raise ValueError("Seeding must be random or registration order.")
    if payload.get("seeding", "random") == "random":
        random.Random(settings["firstSeed"]).shuffle(entrants)
    for seed, p in enumerate(entrants, 1):
        p["seed"] = seed
    n = len(entrants)
    parameters: dict[str, Any] = {
        "legs": integer(payload.get("legs", 1), "Round-robin legs", 1, 10),
        "rounds": integer(
            payload.get("rounds", math.ceil(math.log2(n))),
            "Season/Swiss rounds",
            1,
            100 if kind.startswith("random_season") else n,
        ),
        "losses": integer(payload.get("losses", 3), "Losses before elimination", 1, 100),
        "cut": integer(payload.get("cut", min(n, 4)), "Playoff qualifiers", 2, n),
        "playoffWins": integer(
            payload.get("playoff_wins", 1), "Playoff match wins to advance", 1, 10
        ),
    }
    for key in (
        "reseed",
        "seed_advantage",
        "official_tiebreakers",
        "include_flagged_decks",
        "manual_start",
    ):
        if type(payload.get(key, False)) is not bool:
            raise ValueError(f"{key} must be true or false.")
    deck_tags = payload.get("deck_tags") or []
    if (
        not isinstance(deck_tags, list)
        or len(deck_tags) > 30
        or not all(isinstance(tag, str) and 0 < len(tag.strip()) <= 64 for tag in deck_tags)
    ):
        raise ValueError("Deck tags must be a list of at most 30 tags.")
    if deck_tags:
        # Random decks come only from the decks with at least one of these tags.
        parameters["deckTags"] = list(dict.fromkeys(tag.strip().lower() for tag in deck_tags))
    parameters.update(
        reseed=payload.get("reseed", False),
        seedAdvantage=payload.get("seed_advantage", False),
        officialTiebreakers=payload.get("official_tiebreakers", False),
        # Build your field's "Include decks with warnings or errors": off, a random deck is
        # drawn among the decks with neither (as in the app's deck menus).
        includeFlaggedDecks=payload.get("include_flagged_decks", False),
    )
    if payload.get("manual_start", False):
        # Every match waits for the organizer (to record it or comment on it live).
        parameters["manualStart"] = True

    def power_four(value: int) -> bool:
        return value >= 4 and value & (value - 1) == 0 and (value.bit_length() - 1) % 2 == 0

    if game_format == "commander":
        if kind not in {"single", "groups_cut", "random_season", "random_season_cut"}:
            raise ValueError(
                "Commander supports four-player elimination, groups, or random seasons."
            )
        if n < 4:
            raise ValueError(
                "Commander needs at least four entrants; every table has four players."
            )
        if not kind.startswith("random_season") and n % 4:
            raise ValueError(
                "Commander elimination/groups need complete four-player tables. Use a random season for other field sizes."
            )
        if kind.startswith("random_season"):
            allow_byes = payload.get("allow_season_byes", False)
            if type(allow_byes) is not bool:
                raise ValueError("Allow season byes must be true or false.")
            if "rounds" not in payload:
                step = required_match_step(n)
                parameters["rounds"] = math.ceil(parameters["rounds"] / step) * step
            parameters.update(
                seasonGamesPerPlayer=parameters["rounds"],
                seasonAllowByes=allow_byes,
                seasonScheduleVersion=SCHEDULE_VERSION,
            )
        if kind == "single" and not power_four(n):
            raise ValueError(
                "Commander elimination needs 4, 16, 64, ... entrants. Use a season with a cut for other fields."
            )
        if kind == "random_season_cut" and not power_four(parameters["cut"]):
            raise ValueError("Commander playoffs need 4, 16, 64, ... qualifiers.")
        if kind != "random_season":
            parameters["reseed"] = True
    if kind == "double" and parameters["reseed"]:
        raise ValueError(
            "Double elimination uses a fixed winners/losers bracket; disable reseeding."
        )
    if kind == "groups_cut":
        if n < 4:
            raise ValueError("Group playoffs need at least four entrants, two per group.")
        parameters["groups"] = integer(payload.get("groups", 2), "Groups", 2, n // 2)
        parameters["qualifiersPerGroup"] = integer(
            payload.get("qualifiers_per_group", 1),
            "Qualifiers per group",
            1,
            n // parameters["groups"],
        )
        if game_format == "commander" and (
            parameters["groups"] * 4 != n
            or not power_four(parameters["groups"] * parameters["qualifiersPerGroup"])
        ):
            raise ValueError(
                "Commander groups have four entrants each; qualify 4, 16, 64, ... players in total."
            )
    c: dict[str, Any] = {
        "version": "deepdeck-local-competition/v1",
        "id": uuid.uuid4().hex,
        "name": str(payload.get("name") or "Local competition")[:120],
        "type": kind,
        "format": game_format,
        "status": "running",
        "createdAt": now(),
        "updatedAt": now(),
        "entrants": entrants,
        "parameters": parameters,
        "matches": [],
        "champion": None,
        "activeJobId": None,
        "activeMatchId": None,
        "activeJobs": [],
        "parallelMatches": 1
        if humans
        else integer(
            payload.get("parallel_matches", DEFAULT_PARALLEL_MATCHES),
            "Parallel matches",
            1,
            MAX_PARALLEL_MATCHES,
        ),
        "error": None,
        "playSettings": settings,
        "engineUrl": str(payload.get("engine_url") or "http://127.0.0.1:8787"),
    }
    for entrant in entrants:
        if entrant["kind"] == "human":
            entrant["player_id"] = competition_player_id(c["id"], entrant["id"])
    from .jobs import is_loopback_url

    if not is_loopback_url(c["engineUrl"]):
        raise ValueError("Competitions require your local Engine.")
    players = [p["id"] for p in entrants]
    if kind in {"single", "double"}:
        start_playoffs(c, players, double=kind == "double")
    elif kind in {"round_robin", "round_robin_cut"}:
        round_robin(c, players)
    elif kind == "groups_cut":
        groups: list[dict[str, Any]] = [
            {"id": f"g{i + 1}", "name": f"Group {i + 1}", "players": []}
            for i in range(parameters["groups"])
        ]
        for i, player in enumerate(players):
            row, column = divmod(i, len(groups))
            groups[column if row % 2 == 0 else len(groups) - 1 - column]["players"].append(player)
        c["groups"] = groups
        for group in groups:
            round_robin(c, group["players"], group=group["id"])
    elif kind.startswith("random_season"):
        if parameters.get("seasonScheduleVersion") == SCHEDULE_VERSION:
            pods, byes = season_tables(
                players,
                parameters["rounds"],
                settings["firstSeed"],
                allow_byes=parameters["seasonAllowByes"],
            )
            for number, pod in pods:
                add_match(c, "season", number, pod)
            for number, player in byes:
                key = add_match(c, "season", number, [player, None])
                next(m for m in c["matches"] if m["id"] == key)["seasonBye"] = True
        else:
            random_season_round(c, players, 1)
    else:
        paired_round(c, "swiss" if kind == "swiss_cut" else kind, players, 1)
    advance(c)
    return c


def advance(c: dict[str, Any]) -> None:
    """Propagate byes/dependencies, then generate the next adaptive round."""
    by_id = {m["id"]: m for m in c["matches"]}
    out = withdrawn(c)
    for m in c["matches"]:
        if m["status"] != "pending":
            continue
        reset = m.get("resetAfter")
        if reset:
            first = by_id[reset]
            if first["status"] not in {"done", "bye"}:
                continue
            if first["winner"] == first["players"][0]:
                m.update(status="skipped", winner=first["winner"], players=first["players"])
                continue
        players: list[Any] = []
        for source in m["sources"]:
            if isinstance(source, dict):
                prior = by_id[source["match"]]
                if prior["status"] not in {"done", "bye"}:
                    break
                players.append(prior[source["outcome"]])
            else:
                players.append(source)
        else:
            m["players"] = players
            present = [p for p in players if p]
            active = [p for p in present if p not in out]
            if len(present) < 2:
                m.update(status="bye", winner=active[0] if active else None)
            elif len(present) == 2 and len(active) < 2:
                settle_without_playing(c, m, active[0] if active else None)
            else:
                m["status"] = "ready"
    if any(
        m["status"] in {"pending", "ready", "playing", "dispatching", "error"} for m in c["matches"]
    ):
        return
    kind = c["type"]
    table = standings(c)
    if (
        kind.startswith("random_season")
        and not c.get("playoffSeeds")
        and c["parameters"].get("seasonScheduleVersion") != SCHEDULE_VERSION
    ):
        round_no = max(m["round"] for m in c["matches"] if m["stage"] == "season")
        if round_no < c["parameters"]["rounds"]:
            random_season_round(
                c, [p["id"] for p in c["entrants"] if p["id"] not in out], round_no + 1
            )
            advance(c)
            return
    if kind == "swiss_cut" and not c.get("playoffSeeds"):
        # Swiss rounds paired by match points, then the top cut by the Swiss standings.
        round_no = max(m["round"] for m in c["matches"] if m["stage"] == "swiss")
        if round_no < c["parameters"]["rounds"]:
            players = [r["id"] for r in standings(c, "swiss") if r["id"] not in out]
            paired_round(c, "swiss", players, round_no + 1)
            advance(c)
            return
    if kind in CUT_TYPES and not c.get("playoffSeeds"):
        qualifiers = [r["id"] for r in qualification(c)]
        c["playoffSeeds"] = qualifiers
        if len(qualifiers) == 1:
            # Everybody else was disqualified: there is no bracket to play.
            c.update(champion=qualifiers[0], status="completed", finishedAt=now())
            return
        start_playoffs(c, qualifiers)
        advance(c)
        return
    if c.get("reseedingPlayoffs"):
        last_round = max(m["round"] for m in c["matches"] if m["stage"] == "winners")
        survivors = [
            m["winner"]
            for m in c["matches"]
            if m["stage"] == "winners" and m["round"] == last_round and m["winner"]
        ]
        if len(survivors) > 1:
            survivors.sort(key=lambda p: playoff_seed(c, p))
            size = 4 if c["format"] == "commander" else 2
            pairs = ([survivors[i], survivors[-i - 1]] for i in range(len(survivors) // 2))
            if size == 4:
                count = len(survivors) // 4
                commander_tables: list[list[str]] = [[] for _ in range(count)]
                for i, player in enumerate(survivors):
                    row, column = divmod(i, count)
                    commander_tables[column if row % 2 == 0 else count - 1 - column].append(player)
                next_tables: list[list[Any]] = [*commander_tables]
            else:
                next_tables = list(pairs)
                if len(survivors) % 2:
                    # Both players of a table were disqualified: the middle seed has no opponent.
                    next_tables.append([survivors[len(survivors) // 2], None])
            for players in next_tables:
                key = add_match(c, "winners", last_round + 1, players)
                if len(survivors) == size:
                    c["finalMatch"] = key
            advance(c)
            return
    if kind in {"swiss", "loss_limit"}:
        round_no = max(m["round"] for m in c["matches"])
        players = [
            r["id"]
            for r in table
            if r["id"] not in out
            and (kind != "loss_limit" or r["losses"] < c["parameters"]["losses"])
        ]
        if (kind == "swiss" and round_no < c["parameters"]["rounds"]) or (
            kind == "loss_limit" and len(players) > 1
        ):
            paired_round(c, kind, players, round_no + 1)
            advance(c)
            return
        c["champion"] = players[0] if kind == "loss_limit" and players else table[0]["id"]
    elif c.get("reseedingPlayoffs") or c.get("finalMatch"):
        # A disqualification can leave one survivor before the planned final, or none.
        won = [
            m
            for m in c["matches"]
            if m["stage"] in PLAYOFF_STAGES and m["winner"] and m["winner"] not in out
        ]
        last = max(won, key=lambda m: (m["id"] == c.get("finalMatch"), m["round"]), default=None)
        c["champion"] = last["winner"] if last else table[0]["id"]
    else:
        c["champion"] = table[0]["id"]
    c["status"] = "completed"
    c["finishedAt"] = now()


def record_result(c: dict[str, Any], match_id: str, result: dict[str, Any]) -> None:
    match = next(m for m in c["matches"] if m["id"] == match_id)
    if match["status"] in {"done", "bye", "skipped"}:
        raise ValueError("This match already has a result.")
    winner = result.get("winner")
    seat_ids = local_player_ids(
        next(p for p in c["entrants"] if p["id"] == player).get("kind", "agent")
        for player in match["players"]
    )
    if winner is not None and winner not in seat_ids:
        raise ValueError("The Engine reported an unknown winner.")
    match["attempts"].append(
        copy.deepcopy(
            {
                key: result[key]
                for key in (
                    "winner",
                    "replayId",
                    "winsByPlayerId",
                    "decks",
                    "deckNames",
                    "agents",
                    "seed",
                    "replayStorageError",
                )
                if key in result
            }
        )
    )
    if winner is None and c["type"] not in {
        "round_robin",
        "round_robin_cut",
        "swiss",
        "swiss_cut",
        "groups_cut",
        "random_season",
        "random_season_cut",
    }:
        raise ValueError("An elimination match ended in a draw. Retry it to determine a winner.")
    if winner is None and match["stage"] in {"winners", "losers", "final"}:
        raise ValueError("The playoff match ended in a draw. Retry it to determine a winner.")
    score = result.get("winsByPlayerId")
    scores = [score.get(key, 0) for key in seat_ids] if isinstance(score, dict) else None
    winner_index = seat_ids.index(winner) if winner else None
    won = match["players"][winner_index] if winner_index is not None else None
    lost = (
        next((p for p in match["players"] if p != won), None)
        if len(match["players"]) == 2 and won
        else None
    )
    required = c["parameters"].get("playoffWins", 1) if match["stage"] in PLAYOFF_STAGES else 1
    if required > 1:
        wins = match.setdefault("seriesWins", [0] * len(match["players"]))
        assert winner_index is not None
        wins[winner_index] += 1
        match.setdefault("seriesGames", []).append(
            {
                "winner": won,
                "score": scores,
                "replayId": result.get("replayId"),
                "deckNames": result.get("deckNames", []),
                "finishedAt": now(),
            }
        )
        prior = match.get("score")
        scores = (
            [prior[i] + scores[i] for i in range(len(match["players"]))]
            if prior is not None and scores is not None
            else scores
            if len(match["seriesGames"]) == 1
            else None
        )
        if wins[winner_index] < required:
            match.update(
                status="ready",
                score=scores,
                replayId=result.get("replayId"),
                deckNames=result.get("deckNames", []),
            )
            return
    match.update(
        status="done",
        winner=won,
        loser=lost,
        score=scores,
        replayId=result.get("replayId"),
        deckNames=result.get("deckNames", []),
        deckIds=result.get("decks", []),
        finishedAt=now(),
    )
    advance(c)


def take_series_games(c: dict[str, Any], match: dict[str, Any], job: dict[str, Any]) -> str | None:
    """Record the games of a series its worker finished since the last look; what went wrong, or None.

    The match stays "playing" while the worker goes on, and is "ready" once it ended undecided."""
    details = job.get("details") or {}
    for game in details.get("recentGames") or []:
        number = game.get("completed")
        if type(number) is not int or number <= match.get("jobGames", 0) or game.get("status") == "stopped":
            continue
        match["jobGames"] = number
        try:
            record_result(c, match["id"], game)
        except ValueError as error:
            match["attempts"].append(
                {"jobId": job["id"], "error": str(error), "replayId": game.get("replayId")}
            )
            match["status"] = "error"
            return str(error)
        if match["status"] == "done":
            return None
    if job["status"] in {"running", "queued"}:
        match["status"] = "playing"
    return None


PLAN_KEYS = (
    "type",
    "format",
    "legs",
    "rounds",
    "losses",
    "cut",
    "playoff_wins",
    "groups",
    "qualifiers_per_group",
    "allow_season_byes",
    "reseed",
    "seed_advantage",
    "parallel_matches",
)


def _play_out(c: dict[str, Any]) -> None:
    """Finish every match with its first player winning, through the scheduler."""
    for _ in range(100_000):
        if c["status"] == "completed":
            return
        ready = [m for m in c["matches"] if m["status"] == "ready"]
        if not ready:
            raise ValueError("This competition setup cannot be scheduled.")
        for m in ready:
            players = m["players"]
            winner = next(p for p in players if p)
            m.update(
                status="done",
                winner=winner,
                loser=next((p for p in players if p and p != winner), None)
                if len(players) == 2
                else None,
                score=[int(p == winner) for p in players],
            )
        advance(c)
    raise ValueError("This competition setup cannot be scheduled.")


def competition_size(payload: dict[str, Any]) -> dict[str, Any]:
    """How many matches and games a setup will play, from the scheduler itself.

    The same create_competition() and advance() that run an event build the
    schedule here with placeholder entrants. Adaptive formats whose rounds pair
    by standings (Swiss, N-loss, Legacy random seasons) play exactly floor(n/2)
    matches per round; their counts are closed forms instead of slow pairings.
    Byes are not matches. Ranges come from results: playoff series length, a
    double-elimination reset and the champion's losses in N-loss events.
    """
    raw = payload.get("entrants")
    if not isinstance(raw, list):
        raise ValueError("Add at least two entrants.")
    n = len(raw)
    humans = sum(isinstance(p, dict) and p.get("kind") == "human" for p in raw)
    plan_payload = {key: payload[key] for key in PLAN_KEYS if key in payload}
    plan_payload.update(
        seed=0,
        seeding="registration",
        entrants=[{"agent_id": f"plan-{i}", "name": f"Entrant {i}"} for i in range(n)],
    )
    c = create_competition(plan_payload)
    kind, params = c["type"], c["parameters"]
    paired_by_round = kind in {"swiss", "swiss_cut", "loss_limit"} or (
        kind.startswith("random_season") and params.get("seasonScheduleVersion") != SCHEDULE_VERSION
    )
    reset = 0
    if paired_by_round:
        rounds = params["rounds"]
        if kind == "loss_limit":
            # Every match produces one loss: all but the champion reach the
            # limit; the champion ends with 0 to limit - 1 losses.
            losses = params["losses"]
            lower, upper, byes = (n - 1) * losses, n * losses - 1, None
        else:
            lower = upper = (n // 2) * rounds
            byes = (n % 2) * rounds
        playoff = 0
        if kind in {"random_season_cut", "swiss_cut"}:
            bracket = create_competition(
                {
                    key: plan_payload[key]
                    for key in ("format", "playoff_wins", "reseed", "seed_advantage", "seed")
                    if key in plan_payload
                }
                | {"type": "single", "entrants": plan_payload["entrants"][: params["cut"]]}
            )
            _play_out(bracket)
            playoff = sum(m["status"] == "done" for m in bracket["matches"])
    else:
        _play_out(c)
        played = [m for m in c["matches"] if m["status"] == "done"]
        playoff = sum(m["stage"] in PLAYOFF_STAGES for m in played)
        lower = upper = len(played) - playoff
        byes = sum(m["status"] == "bye" and m["stage"] not in PLAYOFF_STAGES for m in c["matches"])
        # The favourite wins the first grand final here; an upset adds a reset.
        reset = int(kind == "double")
    wins = params.get("playoffWins", 1)
    shortest, longest = GAMES_PER_MATCH[c["format"]]
    matches = {"min": lower + playoff * wins, "max": upper + (playoff + reset) * (2 * wins - 1)}
    return {
        "entrants": n,
        "format": c["format"],
        "matches": matches,
        "encounters": {"min": lower + playoff, "max": upper + playoff + reset},
        "playoffMatchWins": wins,
        "byes": byes,
        "gamesPerMatch": {"min": shortest, "max": longest},
        "games": {"min": matches["min"] * shortest, "max": matches["max"] * longest},
        "parallelMatches": 1
        if humans
        else max(1, min(c["parallelMatches"], machine_parallel_matches())),
    }


def deck_tags(root: Path, deck_id: str) -> set[str]:
    """The deck's tags, in lower case; none when the deck cannot be read."""
    try:
        deck = json.loads(
            (root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return set()
    tags = deck.get("tags") if isinstance(deck, dict) else None
    return {str(t).casefold() for t in tags} if isinstance(tags, list) else set()


class CompetitionService:
    """One serial dispatcher; state persists before and after every child job.

    Failed/stopped child jobs pause the organizer. Explicit resume retries only
    the unfinished match. No fabricated forfeits and no replay duplication.
    """

    def __init__(self, root: Path, manager: Any) -> None:
        self.root, self.manager = root, manager
        self.path = root / ".deepdeck" / "learner.db"
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        self._projections: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS local_competitions (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            # Never silently relaunch a tournament on application startup.
            for key, value in db.execute("SELECT id, payload FROM local_competitions").fetchall():
                c = json.loads(value)
                if c["status"] in {"running", "pausing", "deleting"}:
                    c.update(
                        status="paused",
                        error="Application restarted while deleting this competition. Delete it again to finish."
                        if c["status"] == "deleting"
                        else "Application restarted. Resume to reconnect or retry the unfinished match.",
                    )
                    db.execute(
                        "UPDATE local_competitions SET payload=? WHERE id=?", (json.dumps(c), key)
                    )

    def _connect(self) -> sqlite3.Connection:
        return connect(self.path, timeout=DATABASE_TIMEOUT_SECONDS)

    def _save(self, c: dict[str, Any]) -> None:
        c["updatedAt"] = now()
        c.pop("standings", None)
        c.pop("qualifyingStandings", None)
        c.pop("groupStandings", None)
        for match in c.get("matches", []):
            match.pop("liveScore", None)
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO local_competitions VALUES (?, ?)", (c["id"], json.dumps(c))
            )

    def _read(self, key: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT payload FROM local_competitions WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("Competition not found.")
        c: dict[str, Any] = json.loads(row[0])
        return c

    def _recover_recordings(self, c: dict[str, Any], matches: builtins.list[dict[str, Any]]) -> None:
        # Hydrate old missing recording links without changing outcomes or
        # persisting a read. Current workers report recordings independently.
        from .competition_recordings import recover_attempt_recording

        for match in matches:
            for attempt in match.get("attempts", []):
                if attempt.get("error") and not attempt.get("replayId") and attempt.get("jobId"):
                    recording = recover_attempt_recording(
                        self.root, c["id"], match["id"], self.manager.get(attempt["jobId"])
                    )
                    if recording:
                        attempt["replayId"] = recording

    def get(self, key: str) -> dict[str, Any]:
        c = self._read(key)
        self._recover_recordings(c, c.get("matches", []))
        self._attach_live_scores(c)
        c["standings"] = standings(c)
        c["qualifyingStandings"] = qualification(c) if c["type"] in CUT_TYPES else []
        c["groupStandings"] = [
            {**g, "standings": standings(c, "groups", group=g["id"])} for g in c.get("groups", [])
        ]
        c["projection"] = self._projection(c)
        return c

    def _projection(self, c: dict[str, Any]) -> builtins.list[dict[str, Any]]:
        """The projected bracket, computed again only when a result changed.

        Simulating the rounds left of a 100-player Swiss event takes half a second; an open
        page asks for it every two seconds."""
        from .competition_projection import OPEN, projected_bracket
        from .competition_views import version

        state = version(
            [
                c["status"] == "completed",
                sorted(withdrawn(c)),
                c.get("playoffSeeds"),
                c.get("finalMatch"),
                [
                    [
                        m["id"],
                        m["stage"],
                        m["round"],
                        "open" if m["status"] in OPEN else m["status"],
                        m["players"],
                        m["winner"],
                        m.get("score"),
                        m.get("cancelled"),
                    ]
                    for m in c["matches"]
                ],
            ]
        )
        cached = self._projections.get(c["id"])
        if cached is None or cached[0] != state:
            cached = (state, projected_bracket(c))
            self._projections[c["id"]] = cached
        return copy.deepcopy(cached[1])

    def overview(self, key: str) -> dict[str, Any]:
        """The small answer the open competition page follows (see `competition_views`)."""
        from .competition_views import overview

        view = overview(self._read(key))
        self._recover_recordings(view, view["errorMatches"])
        self._attach_live_scores({"entrants": view["people"], "matches": view["liveMatches"]})
        return view

    def entrants(self, key: str) -> dict[str, Any]:
        return {"entrants": self._read(key)["entrants"]}

    def standings(self, key: str) -> dict[str, Any]:
        from .competition_views import standings_view

        return standings_view(self._read(key))

    def matches(
        self, key: str, stage: str | None = None, number: int | None = None
    ) -> dict[str, Any]:
        """The matches of a stage or of one round, without live scores (the overview has them)."""
        c = self._read(key)
        chosen = [
            m
            for m in c["matches"]
            if (stage is None or m["stage"] == stage) and (number is None or m["round"] == number)
        ]
        self._recover_recordings(c, chosen)
        return {"matches": chosen}

    def bracket(self, key: str) -> dict[str, Any]:
        c = self._read(key)
        chosen = [m for m in c["matches"] if m["stage"] in PLAYOFF_STAGES]
        self._recover_recordings(c, chosen)
        return {
            "matches": chosen,
            "projection": self._projection(c),
            "playoffSeeds": c.get("playoffSeeds") or [],
        }

    def cards(self) -> list[dict[str, Any]]:
        from .competition_views import card

        return [card(c) for c in self.list()]

    def _attach_live_scores(self, c: dict[str, Any]) -> None:
        """Games won so far in each match being played (read only, never saved)."""
        kinds = {p["id"]: p.get("kind", "agent") for p in c["entrants"]}
        for match in c.get("matches", []):
            if match["status"] != "playing" or not match.get("jobId"):
                continue
            job = self.manager.get(match["jobId"]) or {}
            live = (job.get("details") or {}).get("liveScore")
            if not isinstance(live, dict) or not isinstance(live.get("wins"), dict):
                continue
            seats = local_player_ids(kinds[player] for player in match["players"])
            match["liveScore"] = {
                "wins": [int(live["wins"].get(seat, 0)) for seat in seats],
                "gameNumber": live.get("gameNumber"),
            }

    def list(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            values = [
                json.loads(row[0]) for row in db.execute("SELECT payload FROM local_competitions")
            ]
        return sorted(values, key=lambda c: c["createdAt"], reverse=True)

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        from .agent_studio import find_agent

        c = create_competition(payload)
        self._draw_random_entrants(c)
        for p in c["entrants"]:
            if p.get("kind") == "human":
                from .catalogs import downloaded_decks

                if not any(
                    d["id"] == p["deck_id"] for d in downloaded_decks(self.root, c["format"])
                ):
                    raise ValueError(f"{p['name']}: choose a local or imported {c['format']} deck.")
                continue
            _, policy = find_agent(self.root, p["agent_id"])
            if policy.get("format") != c["format"]:
                raise ValueError("Every agent must support the competition's game format.")
            allowed = policy.get("deckVersionIds", [])
            if not allowed or (p["deck_id"] != "random" and p["deck_id"] not in allowed):
                raise ValueError(f"{p['name']}: choose a deck mastered by this agent.")
            if p.get("playbook") and (
                (policy.get("strategyGraph") or {}).get("playbook") or {}
            ).get("enabled"):
                raise ValueError(f"{p['name']}: this pilot already plays with its own playbook.")
            p["agentName"] = policy.get("name", p["name"]) + playbook_suffix(
                playbook_variant(p.get("playbook"))
            )
            p["initialRevision"] = policy.get("revision")
            deck_name = p.get("deckName") or self._deck_name(p["deck_id"])
            p["pilotName"] = f"{p['agentName']} · {deck_name}"
            # Still the builder's default (the pilot's name) or a drawn random agent: renamed.
            p["_defaultName"] = str(p["name"]).casefold().startswith(
                (str(policy.get("name", "")).casefold() or "\0", "random")
            )
        self._name_entrants(c)
        c["deckAdjustments"] = self._check_decks(c)
        with self.lock:
            self._save(c)
            self._start()
        return c

    @staticmethod
    def _name_entrants(c: dict[str, Any]) -> None:
        """A memorable character for every AI entrant still named after its pilot: a name and a
        nickname in a language of their country ("Gontran Lefèvre « Gobelin Comptable »"), unique
        in the competition and the same for the same agent, variant and deck. Every AI entrant gets a `persona` (country flag and
        portrait seed); a name the player typed is kept, and the pilot's technical name stays in
        `pilotName`."""
        from .competition_names import entrant_persona

        renamed = [p for p in c["entrants"] if p.pop("_defaultName", False)]
        taken = {str(p["name"]).casefold() for p in c["entrants"] if p not in renamed}
        for p in c["entrants"]:
            if p.get("kind") == "human":
                continue
            rename = p in renamed
            persona = entrant_persona(
                p["agent_id"], p.get("playbook"), p["deck_id"], taken, rename=rename
            )
            if rename:
                p["name"] = str(persona.pop("name"))
                taken.update((str(persona["nickname"]).casefold(), p["name"].casefold()))
            p["persona"] = persona

    def _draw_random_entrants(self, c: dict[str, Any]) -> None:
        """Draw every random agent and deck once, from the tournament seed, before any match.

        The drawn agent/deck replace "random" on the entrant for every match of the event;
        ``randomAgent``/``randomDeck`` keep that they were drawn, for display. Each entrant has
        its own generator (keyed by its registration id), so a draw does not depend on seeding.
        """
        from .agent_studio import find_agent, is_general_agent, list_agents

        wanted = set(c.get("parameters", {}).get("deckTags") or [])
        pool: builtins.list[dict[str, Any]] | None = None
        for p in c["entrants"]:
            if p.get("kind") == "human" or "random" not in (p["agent_id"], p["deck_id"]):
                continue
            rng = random.Random(f"competition-entrant:{c['playSettings']['firstSeed']}:{p['id']}")
            if p["agent_id"] == "random":
                if pool is None:
                    pool = [
                        a
                        for a in list_agents(self.root)
                        if a.get("format") == c["format"]
                        and deck_legality.legal_deck_ids(
                            self.root,
                            [
                                str(d["id"])
                                for d in a.get("decks", [])
                                if not d.get("unavailable")
                                and (not wanted or wanted & deck_tags(self.root, str(d["id"])))
                            ],
                        )
                    ]
                # A random agent is a general one when any exists: a deck's own pilot is not drawn.
                if any(is_general_agent(a) for a in pool):
                    pool = [a for a in pool if is_general_agent(a)]
                # Every pilot, and its "· Playbook" variant where the format offers one.
                options = [(a, False) for a in pool] + [
                    (a, True)
                    for a in pool
                    if c["format"] in PLAYBOOK_FORMATS
                    and "benchmark-opponent" not in (a.get("tags") or [])
                    and not ((a.get("strategyGraph") or {}).get("playbook") or {}).get("enabled")
                ]
                if not options:
                    raise ValueError(
                        f"{p['name']}: no {c['format']} agent with an available deck can be drawn."
                    )
                options.sort(key=lambda option: (str(option[0].get("id")), option[1]))
                agent, playbook = options[rng.randrange(len(options))]
                drawn = str(agent.get("name", "AI")) + (" · Playbook" if playbook else "")
                if p["name"].casefold().startswith("random"):
                    p["name"] = drawn
                elif playbook and "playbook" not in p["name"].casefold():
                    p["name"] = f"{p['name'][:89]} · Playbook"
                p.update(agent_id=str(agent["id"]), randomAgent=True)
                if playbook:
                    p["playbook"] = True
                p["deck_id"] = "random"
            policy = find_agent(self.root, p["agent_id"])[1]
            ids = [str(d) for d in policy.get("deckVersionIds", [])]
            downloaded = [
                d for d in ids if (self.root / ".deepdeck" / "decks" / f"{d}.json").is_file()
            ]
            if wanted:
                downloaded = [d for d in downloaded if wanted & deck_tags(self.root, d)]
                if not downloaded:
                    raise ValueError(
                        f"{p['name']}: this agent masters no deck tagged "
                        f"{' or '.join(sorted(wanted))}. Choose other tags."
                    )
            # A missing download is reported when the match starts, as for a chosen deck.
            # A random draw never picks a deck that cannot be made legal, and picks one with
            # warnings only when the field includes them.
            legal = deck_legality.legal_deck_ids(self.root, downloaded)
            include = c.get("parameters", {}).get("includeFlaggedDecks", False)
            candidates = (
                legal if include else deck_legality.clean_deck_ids(self.root, legal)
            ) or ([] if downloaded else ids)
            # A draft deck enters only when picked by hand, never by a random draw.
            finished = [d for d in candidates if not self._is_draft(d)]
            if candidates and not finished:
                raise ValueError(
                    f"{p['name']}: every deck this agent can draw is tagged draft. "
                    "Pick a draft deck by hand, or remove its draft tag in Decks."
                )
            candidates = finished
            if not candidates:
                raise ValueError(
                    f"{p['name']}: choose a deck mastered by this agent."
                    if not downloaded
                    else f"{p['name']}: none of this agent's decks is legal in {c['format']}."
                    if not legal
                    else f"{p['name']}: every deck of this agent has warnings. Tick "
                    "Include decks with warnings or errors, or fix a deck in Decks."
                )
            deck_id = candidates[rng.randrange(len(candidates))]
            p.update(deck_id=deck_id, randomDeck=True, deckName=self._deck_name(deck_id))

    def _is_draft(self, deck_id: str) -> bool:
        """Whether the deck carries the `draft` tag (work in progress)."""
        return "draft" in deck_tags(self.root, deck_id)

    def _deck_name(self, deck_id: str) -> str:
        try:
            deck = json.loads(
                (self.root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text(encoding="utf-8")
            )
            return str(deck.get("name") or deck_id)
        except (OSError, ValueError, AttributeError):
            return deck_id

    def public_deck_names(self, c: dict[str, Any]) -> dict[str, str]:
        """Each entrant's deck by name, never by its local id, even when the deck is gone."""
        played = {
            player: name
            for m in c["matches"]
            for player, name in zip(m.get("players") or [], m.get("deckNames") or [], strict=False)
        }
        names = {}
        for p in c["entrants"]:
            name = p.get("deckName") or self._deck_name(p["deck_id"])
            names[p["id"]] = (
                name if name != p["deck_id"] else played.get(p["id"]) or "Deck not named"
            )
        return names

    def _check_decks(self, c: dict[str, Any]) -> builtins.list[dict[str, Any]]:
        """Refuse a deck no removal can fix; list the ones a match will trim."""
        from .agent_studio import find_agent

        adjusted: dict[str, dict[str, Any]] = {}
        for p in c["entrants"]:
            ids = [p["deck_id"]]
            if p["deck_id"] == "random":
                ids = find_agent(self.root, p["agent_id"])[1].get("deckVersionIds", [])
            for deck_id in ids:
                path = self.root / ".deepdeck" / "decks" / f"{deck_id}.json"
                try:
                    deck = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue  # A missing download is reported when the match starts.
                report = deck_legality.check(self.root, deck)
                name = str(deck.get("name", deck_id))
                if report["status"] == "illegal":
                    raise ValueError(
                        f"{p['name']}: {name} cannot be made into a legal {c['format']} deck: "
                        f"{deck_legality.describe(report)}"
                    )
                if report["status"] == "adjusted":
                    adjusted[str(deck_id)] = {"deckId": str(deck_id), "name": name, **report}
        return list(adjusted.values())

    def control(self, key: str, action: str) -> dict[str, Any]:
        with self.lock:
            c = self.get(key)
            if action == "pause" and c["status"] == "running":
                c["status"] = "pausing" if active_jobs(c) else "paused"
            elif action == "resume" and c["status"] in {"paused", "pausing"}:
                # Resuming while other matches finish (after a failure or a pause) keeps
                # them playing and requeues the failed match.
                c.update(status="running", error=None)
                if c["parameters"].get("manualStart"):
                    c["startRequested"] = True
                for m in c["matches"]:
                    if out_of_memory(m):
                        continue  # It would fail again: it waits for the organizer (`awaited_decision`).
                    if m["status"] == "dispatching" and m.get("dispatchId"):
                        # Recover the narrow crash window between persisting a
                        # JobManager child and attaching its id to this event.
                        with self._connect() as db:
                            row = db.execute(
                                "SELECT payload FROM jobs WHERE json_extract(payload, '$.details.competitionDispatchId')=?",
                                (m["dispatchId"],),
                            ).fetchone()
                        if row:
                            job = json.loads(row[0])
                            m.update(status="playing", jobId=job["id"])
                            set_active_jobs(
                                c, [*active_jobs(c), {"jobId": job["id"], "matchId": m["id"]}]
                            )
                            continue
                    if m["status"] in {"error", "dispatching"}:
                        m["status"] = "ready"
            else:
                raise ValueError("This competition cannot perform that action right now.")
            self._save(c)
            self._start()
            return self.get(key)

    def retry_match(self, key: str, match_id: str) -> dict[str, Any]:
        """Forget a failed match's attempts and queue it again (it plays on the next resume,
        or at once while the event runs). Its interrupted recordings stay in Replays."""
        with self.lock:
            c = self.get(key)
            match = next((m for m in c["matches"] if m["id"] == match_id), None)
            if match is None:
                raise KeyError(match_id)
            if match["status"] != "error":
                raise ValueError("Only a failed match can be retried from scratch.")
            match.update(status="ready", attempts=[])
            if c.get("error") and not any(m["status"] == "error" for m in c["matches"]):
                c["error"] = None
            self._save(c)
            self._start()
            return self.get(key)

    def end_match(self, key: str, match_id: str, winner: str | None) -> dict[str, Any]:
        """Stop a match for good and go on with the event.

        The organizer gives the win to one player (a forfeit), or records no result, which a
        playoff match cannot have: somebody must advance.
        """
        with self.lock:
            c = self.get(key)
            match = next((m for m in c["matches"] if m["id"] == match_id), None)
            if match is None:
                raise KeyError(match_id)
            self._check_open(c)
            if match["status"] not in UNDECIDED:
                raise ValueError("Only a match that is waiting or being played can be ended.")
            if winner is None and match["stage"] in PLAYOFF_STAGES:
                raise ValueError("A playoff match needs a winner: choose who advances.")
            if winner is not None and winner not in [p for p in match["players"] if p]:
                raise ValueError("The winner must be a player of this match.")
            stopped = self._settle(c, [(match, winner)])
        self._stop_workers(stopped)
        return self.get(key)

    def disqualify(self, key: str, player_id: str) -> dict[str, Any]:
        """Remove an entrant: every match they have left goes to the opponent.

        Results already played stay. The entrant ranks last and cannot qualify.
        """
        with self.lock:
            c = self.get(key)
            entrant = next((p for p in c["entrants"] if p["id"] == player_id), None)
            if entrant is None:
                raise KeyError(player_id)
            self._check_open(c)
            if c["format"] == "commander":
                raise ValueError("A Commander table needs its four players: end the match instead.")
            if entrant.get("disqualified"):
                raise ValueError("This entrant is already disqualified.")
            if len(c["entrants"]) - len(withdrawn(c)) < 2:
                raise ValueError("The last entrant cannot be disqualified.")
            entrant["disqualified"] = True
            out = withdrawn(c)
            stopped = self._settle(
                c,
                [
                    (m, next((p for p in m["players"] if p and p not in out), None))
                    for m in c["matches"]
                    if m["status"] in UNDECIDED and player_id in m["players"]
                ],
            )
        self._stop_workers(stopped)
        return self.get(key)

    @staticmethod
    def _check_open(c: dict[str, Any]) -> None:
        if c["status"] in {"completed", "deleting"}:
            raise ValueError("This competition is over; its results can no longer change.")

    def _settle(
        self, c: dict[str, Any], decided: builtins.list[tuple[dict[str, Any], str | None]]
    ) -> builtins.list[str]:
        """Record the decisions and move the event on; returns the jobs left to stop."""
        keys = {match["id"] for match, _ in decided}
        stopped = [job["jobId"] for job in active_jobs(c) if job["matchId"] in keys]
        for match, winner in decided:
            if match.get("jobId") in stopped:
                # Keeps the interrupted recording reachable from the match.
                match["attempts"].append(
                    {"jobId": match["jobId"], "error": "Ended by the organizer."}
                )
            settle_without_playing(c, match, winner)
        set_active_jobs(c, [job for job in active_jobs(c) if job["matchId"] not in keys])
        if c.get("error") and not any(m["status"] == "error" for m in c["matches"]):
            c["error"] = None
        if c["status"] == "pausing" and not active_jobs(c):
            c["status"] = "paused"
        advance(c)
        self._save(c)
        self._start()
        return stopped

    def _stop_workers(self, job_ids: builtins.list[str]) -> None:
        """Outside the lock: a worker may take seconds to save its interrupted recording."""
        for job_id in job_ids:
            if not self.manager.terminate(job_id):
                raise RuntimeError(
                    "The decision is recorded, but a match worker could not be stopped. "
                    "Stop it from Resources."
                )

    def set_parallel_matches(self, key: str, value: Any) -> dict[str, Any]:
        """Change how many matches play at once, at any point of an unfinished event.

        Lowering it never stops a running match: those finish, and fewer start after them.
        """
        with self.lock:
            c = self.get(key)
            if c["status"] in {"completed", "deleting"}:
                raise ValueError("This competition is over; its matches are no longer scheduled.")
            if any(p.get("kind") == "human" for p in c.get("entrants", [])):
                raise ValueError("A competition with local players plays one match at a time.")
            c["parallelMatches"] = integer(value, "Parallel matches", 1, MAX_PARALLEL_MATCHES)
            self._save(c)
            return self.get(key)

    def set_match_timeout(self, key: str, value: Any) -> dict[str, Any]:
        """Change how long a match may last, at any point of an unfinished event.

        A running match keeps the limit it started with; those that start after take the new one.
        """
        with self.lock:
            c = self.get(key)
            if c["status"] in {"completed", "deleting"}:
                raise ValueError("This competition is over; its matches are no longer scheduled.")
            c["playSettings"] = {**c["playSettings"], "matchTimeoutSeconds": match_timeout(value)}
            self._save(c)
            return self.get(key)

    def average_match_seconds(self, game_format: str) -> tuple[float, int] | None:
        """Mean wall-clock time of recent completed competition matches."""
        formats = {c["id"]: c.get("format", "legacy") for c in self.list()}
        try:
            with self._connect() as db:
                rows = db.execute(
                    "SELECT payload FROM jobs WHERE kind='playtest.batch' "
                    "AND json_extract(payload, '$.status')='completed' "
                    "AND json_extract(payload, '$.details.competitionId') IS NOT NULL "
                    "ORDER BY created_at DESC LIMIT 500"
                ).fetchall()
        except sqlite3.OperationalError:
            return None
        durations: builtins.list[float] = []
        for (value,) in rows:
            job = json.loads(value)
            if formats.get((job.get("details") or {}).get("competitionId")) != game_format:
                continue
            try:
                seconds = (
                    datetime.fromisoformat(job["finished_at"])
                    - datetime.fromisoformat(job["started_at"])
                ).total_seconds()
            except (KeyError, TypeError, ValueError):
                continue
            if seconds > 0:
                # A worker plays every game of a series.
                played = (job.get("details") or {}).get("completed")
                durations.append(seconds / max(1, played if type(played) is int else 1))
            if len(durations) == RECENT_MATCHES:
                break
        return (sum(durations) / len(durations), len(durations)) if durations else None

    def plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        size = competition_size(payload)
        measured = self.average_match_seconds(size["format"])
        per_match = measured[0] if measured else DEFAULT_MATCH_SECONDS[size["format"]]
        parallel = size["parallelMatches"]
        size["duration"] = {
            "secondsPerMatch": round(per_match),
            "source": "recent" if measured else "default",
            "sampleSize": measured[1] if measured else 0,
            # Formats with few matches per round cannot always fill every slot.
            "minSeconds": round(size["matches"]["min"] * per_match / parallel),
            "maxSeconds": round(size["matches"]["max"] * per_match / parallel),
        }
        return size

    def _raw(self, key: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT payload FROM local_competitions WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("Competition not found.")
        value: dict[str, Any] = json.loads(row[0])
        return value

    def _job_ids(self, c: dict[str, Any]) -> builtins.list[str]:
        """Every child job this competition ever dispatched, newest state first."""
        ids = [job["jobId"] for job in active_jobs(c)]
        for m in c["matches"]:
            ids.append(m.get("jobId"))
            ids.extend(attempt.get("jobId") for attempt in m.get("attempts", []))
        try:
            with self._connect() as db:
                # Includes a child created just before a crash, never attached.
                ids.extend(
                    row[0]
                    for row in db.execute(
                        "SELECT id FROM jobs WHERE json_extract(payload, '$.details.competitionId')=?",
                        (c["id"],),
                    )
                )
        except sqlite3.OperationalError:
            pass  # No job has ever been recorded in this data folder.
        return [str(key) for key in dict.fromkeys(ids) if key]

    def delete(self, key: str, *, force: bool = False) -> dict[str, Any]:
        """Stop the competition's matches, then remove it and its own artifacts.

        Kept: replays (finished and interrupted), favourites and statistics; they
        are stored independently of competitions. Removed: the competition record
        (bracket, standings, attempts) and the finished child jobs that played its
        matches, with their worker logs and batch working folders.
        """
        with self.lock:
            # Holding the scheduler lock: no tick is half-way through this event.
            c = self._raw(key)
            if c["status"] == "deleting":
                raise CompetitionInUse("This competition is already being deleted.")
            job_ids = self._job_ids(c)
            live = [
                job_id
                for job_id in job_ids
                if (self.manager.get(job_id) or {}).get("status") in {"running", "queued"}
            ]
            humans = {p["id"] for p in c["entrants"] if p.get("kind") == "human"}
            human_live = any(
                m.get("jobId") in live and humans.intersection(p for p in m["players"] if p)
                for m in c["matches"]
            ) or any(
                (self.manager.get(job_id) or {}).get("kind") == "playtest.table" for job_id in live
            )
            if human_live and not force:
                raise CompetitionInUse(
                    "A player is at a table in this competition. Finish or leave the match "
                    "first, or delete with force to stop it."
                )
            # The scheduler skips this status: nothing is dispatched or saved for
            # this event while its workers stop outside the lock.
            c["status"] = "deleting"
            self._save(c)
        try:
            stuck = [job_id for job_id in live if not self.manager.terminate(job_id)]
        except Exception:
            logger.exception("Could not stop the matches of competition %s.", key)
            stuck = live or [key]
        with self.lock:
            if stuck:
                c = self._raw(key)
                c.update(
                    status="paused",
                    error="Deletion stopped: a match worker could not be terminated. Try again.",
                )
                self._save(c)
                raise RuntimeError("A match worker could not be stopped. Nothing was deleted.")
            jobs_removed = self.manager.discard_jobs(self._job_ids(self._raw(key)))
            with self._connect() as db:
                db.execute("DELETE FROM local_competitions WHERE id=?", (key,))
        return {
            "id": key,
            "deleted": True,
            "stoppedJobs": len(live),
            "removedJobs": jobs_removed,
            "kept": ["replays", "favourites", "statistics"],
        }

    def _start(self) -> None:
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True, name="local-competitions")
            self.thread.start()

    def _run(self) -> None:
        while True:
            with self.lock:
                try:
                    active = [c for c in self.list() if c["status"] in {"running", "pausing"}]
                except Exception:
                    # A busy database must not end scheduling for every event.
                    logger.exception("Could not read local competitions; retrying.")
                    active = None
                if active == []:
                    self.thread = None
                    return
                for c in active or []:
                    try:
                        self.tick(c)
                    except Exception:
                        # tick() records its own failures; this guards the save
                        # of that failure. The next iteration retries.
                        logger.exception("Local competition %s could not be updated.", c.get("id"))
            threading.Event().wait(1)

    def tick(self, c: dict[str, Any]) -> None:
        match = None
        try:
            playing: list[dict[str, str]] = []
            failure: str | None = None
            for active in active_jobs(c):
                current = next(m for m in c["matches"] if m["id"] == active["matchId"])
                job = self.manager.get(active["jobId"])
                series = bool(((job or {}).get("details") or {}).get("series"))
                if job and series:
                    problem = take_series_games(c, current, job)
                    if problem is not None:
                        if job["status"] in {"running", "queued"}:
                            self.manager.stop(job["id"])
                        failure = failure or problem
                        continue
                    if current["status"] == "done":
                        continue  # Its worker is ending by itself.
                if job and job["status"] in {"running", "queued"}:
                    if series:
                        self.manager.set_last_game(job["id"], c["status"] != "running")
                    # Each game of a series has the whole time.
                    started = (job.get("details") or {}).get("gameStartedAt") or job.get("started_at")
                    if started:
                        elapsed = (
                            datetime.now(timezone.utc) - datetime.fromisoformat(started)
                        ).total_seconds()
                        limit = ((job.get("details") or {}).get("playSettings") or {}).get(
                            "matchTimeoutSeconds", c["playSettings"]["matchTimeoutSeconds"]
                        )
                        if limit is not None and elapsed > limit + 60:
                            # A synchronous policy can starve the worker's own
                            # asyncio timeout. Enforce a separate parent deadline.
                            self.manager.stop(job["id"])
                            current["attempts"].append(
                                {
                                    "jobId": job["id"],
                                    "error": "Worker exceeded the match safety limit and shutdown grace.",
                                }
                            )
                            current["status"] = "error"
                            failure = failure or (
                                "Worker exceeded the match safety limit. Competition paused without assigning a loss."
                            )
                            continue
                    playing.append(active)
                    continue
                progress = (job or {}).get("details") or {}
                if job and job["status"] in {"stopped", "failed"}:
                    from .competition_recordings import recover_completed_result

                    # A stop that raced the end of a finished game keeps its result.
                    recovered = recover_completed_result(self.root, c["id"], current["id"], job)
                    if recovered is not None:
                        record_result(c, current["id"], recovered)
                        continue
                if job and series and job["status"] == "completed" and current.get("jobGames"):
                    continue  # Paused, or short of memory: the series goes on in another worker.
                if not job or job["status"] != "completed" or progress.get("completed") != 1:
                    logs = (job or {}).get("logs") or [
                        "The local match stopped without a completed result."
                    ]
                    reason, starved = failure_reason(logs)
                    starved = starved or (job or {}).get("exit_code") in MEMORY_EXIT_CODES
                    current["attempts"].append(
                        {
                            "jobId": (job or {}).get("id"),
                            "error": f"{OUT_OF_MEMORY} ({reason})" if starved else reason,
                            "replayId": progress.get("replayId"),
                        }
                    )
                    current["status"] = "error"
                    if not starved:  # The other matches go on: only this one needs a decision.
                        failure = failure or reason
                    continue
                record_result(c, current["id"], progress)
            set_active_jobs(c, playing)
            if failure is not None:
                # Let the other matches finish and record their results; the
                # failed match is retried only on an explicit resume.
                c.update(status="pausing" if playing else "paused", error=failure)
                self._save(c)
                return
            if c["status"] == "pausing" and not playing:
                c["status"] = "paused"
            if c["status"] != "running":
                self._save(c)
                return
            advance(c)
            if c["status"] == "completed":
                self._save(c)
                return
            manual = bool(c["parameters"].get("manualStart"))
            while len(playing) < (1 if manual else parallel_match_limit(c)):
                if playing and not admits_another_match():
                    # The next match waits for memory; one match always plays.
                    break
                match = next((m for m in c["matches"] if m["status"] == "ready"), None)
                if match is None:
                    break
                if manual and not c.pop("startRequested", False) and not match.get("seriesGames"):
                    # Played one at a time, each when the organizer asks for it.
                    c["status"] = "paused"
                    match = None
                    break
                job = self._dispatch(c, match)
                playing.append({"jobId": job["id"], "matchId": match["id"]})
                set_active_jobs(c, playing)
                self._save(c)
                match = None
            if not playing and not any(m["status"] == "ready" for m in c["matches"]):
                awaited = awaited_decision(c)
                if awaited is None:
                    raise ValueError("No match is ready to play.")
                c.update(status="paused", error=awaited)
            self._save(c)
        except Exception as error:
            if match and match["status"] != "done":
                match["status"] = "error"
            c.update(status="pausing" if active_jobs(c) else "paused", error=str(error))
            self._save(c)

    def _dispatch(self, c: dict[str, Any], match: dict[str, Any]) -> dict[str, Any]:
        people = {p["id"]: p for p in c["entrants"]}
        seats = [
            {
                "kind": people[p].get("kind", "agent"),
                "agent_id": people[p]["agent_id"],
                "deck_id": people[p]["deck_id"],
                **playbook_field(playbook_variant(people[p].get("playbook"))),
                **(
                    {
                        "player_id": competition_player_id(c["id"], p),
                        "player_name": people[p]["name"],
                    }
                    if people[p].get("kind") == "human"
                    # The entrant's character: its name on the table and in the replay, with its
                    # flag and portrait; the pilot keeps its own name in the statistics.
                    else {"display_name": people[p]["name"], "persona": people[p]["persona"]}
                    if people[p].get("persona")
                    else {}
                ),
            }
            for p in match["players"]
        ]
        has_human = any(s["kind"] == "human" for s in seats)
        settings = c["playSettings"]
        # Stable per-match/attempt seed, including deterministic explicit seed 0.
        index = c["matches"].index(match)
        seed = (settings["firstSeed"] + index * 1009 + len(match["attempts"])) % (2**31)
        opening = (
            ((index + len(match.get("seriesGames", []))) % len(seats)) + 1
            if settings["startingSeat"] == "rotate"
            else settings["startingSeat"]
        )
        if match["stage"] in PLAYOFF_STAGES and c["parameters"].get("seedAdvantage", False):
            best = min(range(len(seats)), key=lambda i: playoff_seed(c, match["players"][i]))
            opening = (best + len(match.get("seriesGames", []))) % len(seats) + 1
        match.update(status="dispatching", seed=seed, dispatchId=uuid.uuid4().hex, jobGames=0)
        self._save(c)
        required = c["parameters"].get("playoffWins", 1) if match["stage"] in PLAYOFF_STAGES else 1
        # A series between agents is played by one worker: they keep what they computed about the
        # decks, and what they saw of the opponent's, from one game to the next.
        series = (
            {
                "winsNeeded": required,
                "wins": dict(
                    zip(
                        local_player_ids("agent" for _ in seats),
                        match.get("seriesWins") or [0] * len(seats),
                        strict=True,
                    )
                ),
                "alternate": settings["startingSeat"] == "rotate"
                or c["parameters"].get("seedAdvantage", False),
            }
            if required > 1 and not has_human
            else None
        )
        job: dict[str, Any] = self.manager.create(
            {
                "kind": "playtest.table" if has_human else "playtest.batch",
                "format": c["format"],
                "games": 2 * required - 1 - len(match.get("seriesGames", [])) if series else 1,
                **({"series": series} if series else {}),
                "seats": seats,
                "engine_url": c["engineUrl"],
                "seed": seed,
                "starting_seat": opening,
                "ai_speed": settings["aiSpeed"],
                "human_decision_timeout_seconds": settings["humanDecisionTimeoutSeconds"]
                if has_human
                else None,
                "max_turns": settings["maxTurns"],
                "match_timeout_seconds": settings["matchTimeoutSeconds"]
                if has_human
                else settings["matchTimeoutSeconds"] or DEFAULT_MATCH_TIMEOUT_SECONDS,
                "competition_id": c["id"],
                "competition_match_id": match["id"],
                "competition_dispatch_id": match["dispatchId"],
            }
        )
        match.update(status="playing", jobId=job["id"], seed=seed)
        return job
