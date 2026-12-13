"""Benchmarks: many AI matches of one agent and deck against a fixed opponent pool.

A benchmark answers "how strong is this deck in this pilot's hands?" with a
win rate and its 95% Wilson interval, overall, per opponent, for game 1
(before sideboarding) and for the games after it, and on the play or on the
draw. Every match is an ordinary one-match ``playtest.batch`` job, so replays,
statistics and the Engine's best-of-three sideboarding all work as usual.
"""

from __future__ import annotations

import builtins
import json
import math
import secrets
import sqlite3
import threading
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .play_settings import local_play_settings

SCHEMA_VERSION = "deepdeck-benchmark/v1"
SUBJECT_PLAYER_ID = "batch-seat-1"
BASELINES = ("random", "reference")
MAX_MATCHES_PER_OPPONENT = 500
DEFAULT_MATCHES_PER_OPPONENT = 10
# Beating random legal actions only proves the pilot works: a short check.
RANDOM_CHECK_MATCHES = 3
MAX_OPPONENTS = 40
DEFAULT_PARALLEL_MATCHES = 4
MAX_PARALLEL_MATCHES = 8
BASELINE_NAMES = {"random": "Baseline · Random", "reference": "Baseline · Reference"}
RANDOM_AGENT_SOURCE = '''"""Benchmark baseline: plays a uniformly random legal action."""
from deepdeck_examples.random_baseline import build_random_agent


def build_agent(policy):
    return build_random_agent(int(policy.get("randomSeed", 1)))
'''


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def wilson_interval(wins: int, total: int, z: float = 1.959963984540054) -> list[float] | None:
    """95% Wilson score interval for a win rate; None without games."""
    if total <= 0:
        return None
    proportion = wins / total
    denominator = 1 + z * z / total
    centre = proportion + z * z / (2 * total)
    margin = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total))
    return [max(0.0, (centre - margin) / denominator), min(1.0, (centre + margin) / denominator)]


def record(outcomes: Iterable[str | None]) -> dict[str, Any]:
    """Wins, losses and draws from the subject's side. Draws are not wins."""
    values = list(outcomes)
    wins = sum(value == "win" for value in values)
    losses = sum(value == "loss" for value in values)
    draws = len(values) - wins - losses
    total = len(values)
    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "winRate": wins / total if total else None,
        "confidence95": wilson_interval(wins, total),
    }


def _outcome(winner: str | None) -> str:
    if winner is None:
        return "draw"
    return "win" if winner == SUBJECT_PLAYER_ID else "loss"


def _breakdown(matches: list[dict[str, Any]]) -> dict[str, Any]:
    results = [m["result"] for m in matches]
    rounds = [r for result in results for r in result.get("rounds", [])]
    return {
        "matches": record(_outcome(result.get("winner")) for result in results),
        "games": record(_outcome(r.get("winnerPlayerId")) for r in rounds),
        "gameOne": record(
            _outcome(r.get("winnerPlayerId")) for r in rounds if r.get("gameNumber") == 1
        ),
        "postSideboard": record(
            _outcome(r.get("winnerPlayerId")) for r in rounds if int(r.get("gameNumber", 1)) > 1
        ),
        # Who opens game 1 is set by the benchmark; later games follow the
        # Engine's loser-chooses rule, so only game 1 is split by play/draw.
        "gameOneOnThePlay": record(
            _outcome(r.get("winnerPlayerId"))
            for m in matches
            if m.get("subjectStarts")
            for r in m["result"].get("rounds", [])
            if r.get("gameNumber") == 1
        ),
        "gameOneOnTheDraw": record(
            _outcome(r.get("winnerPlayerId"))
            for m in matches
            if not m.get("subjectStarts")
            for r in m["result"].get("rounds", [])
            if r.get("gameNumber") == 1
        ),
    }


def summarize(b: dict[str, Any]) -> dict[str, Any]:
    done = [m for m in b["matches"] if m["status"] == "done"]
    random_ids = {o["id"] for o in b["opponents"] if o["kind"] == "random"}
    field = [m for m in done if m["opponentId"] not in random_ids]
    check = record(
        _outcome(m["result"].get("winner")) for m in done if m["opponentId"] in random_ids
    )
    return {
        # The headline is the real field; the random baseline is a pass/fail
        # check that the pilot works, never part of the win rate.
        **_breakdown(field),
        "randomCheck": {
            **check,
            "passed": None if not check["total"] else check["wins"] * 2 > check["total"],
        }
        if random_ids
        else None,
        "progress": {
            "done": len(done),
            "errors": sum(m["status"] == "error" for m in b["matches"]),
            "total": len(b["matches"]),
        },
        "byOpponent": [
            {
                "opponentId": opponent["id"],
                "kind": opponent["kind"],
                "agentName": opponent.get("agentName"),
                "deckId": opponent["deckId"],
                "deckName": opponent.get("deckName"),
                **_breakdown([m for m in done if m["opponentId"] == opponent["id"]]),
            }
            for opponent in b["opponents"]
        ],
    }


def difference_interval(wins_a: int, total_a: int, wins_b: int, total_b: int) -> list[float] | None:
    """95% Newcombe (hybrid Wilson) interval for win rate A minus win rate B."""
    first, second = wilson_interval(wins_a, total_a), wilson_interval(wins_b, total_b)
    if first is None or second is None:
        return None
    p1, p2 = wins_a / total_a, wins_b / total_b
    low = p1 - p2 - math.sqrt((p1 - first[0]) ** 2 + (second[1] - p2) ** 2)
    high = p1 - p2 + math.sqrt((first[1] - p1) ** 2 + (p2 - second[0]) ** 2)
    return [max(-1.0, low), min(1.0, high)]


def compare_records(variant: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """Variant minus base win rate, its interval and a plain verdict."""
    interval = difference_interval(variant["wins"], variant["total"], base["wins"], base["total"])
    if interval is None:
        verdict = "no-data"
    elif interval[0] > 0:
        verdict = "better"
    elif interval[1] < 0:
        verdict = "worse"
    else:
        verdict = "inconclusive"
    return {
        "difference": None
        if variant["winRate"] is None or base["winRate"] is None
        else variant["winRate"] - base["winRate"],
        "confidence95": interval,
        "verdict": verdict,
    }


def _field_matches(b: dict[str, Any]) -> dict[str, dict[str, Any]]:
    random_ids = {o["id"] for o in b["opponents"] if o["kind"] == "random"}
    return {
        m["id"]: m
        for m in b["matches"]
        if m["status"] == "done" and m["opponentId"] not in random_ids
    }


def compare_benchmarks(base: dict[str, Any], variant: dict[str, Any]) -> dict[str, Any]:
    """Compare two benchmarks laid out on the same opponents and seeds.

    Matches with the same id used the same opponent, opener and shuffle seed,
    so the discordant pairs show where the change actually swung a match.
    """
    base_summary, variant_summary = summarize(base), summarize(variant)
    base_matches, variant_matches = _field_matches(base), _field_matches(variant)
    shared = sorted(base_matches.keys() & variant_matches.keys())

    def won(match: dict[str, Any]) -> bool:
        return bool(match["result"].get("winner") == SUBJECT_PLAYER_ID)

    return {
        **{
            key: compare_records(variant_summary[key], base_summary[key])
            for key in ("matches", "games", "gameOne", "postSideboard")
        },
        "pairs": {
            "total": len(shared),
            "variantOnly": sum(
                won(variant_matches[i]) and not won(base_matches[i]) for i in shared
            ),
            "baseOnly": sum(won(base_matches[i]) and not won(variant_matches[i]) for i in shared),
        },
        "byOpponent": [
            {
                "opponentId": base_row["opponentId"],
                "agentName": base_row.get("agentName"),
                "deckName": base_row.get("deckName"),
                "matches": compare_records(variant_row["matches"], base_row["matches"]),
                "games": compare_records(variant_row["games"], base_row["games"]),
            }
            for base_row, variant_row in zip(
                base_summary["byOpponent"], variant_summary["byOpponent"], strict=True
            )
            if base_row["kind"] != "random"
        ],
    }


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be a whole number between {minimum} and {maximum}.")
    return int(value)


def create_benchmark(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a request and lay out every match; agents are resolved later."""
    game_format = str(payload.get("format", "legacy")).casefold()
    if game_format not in {"legacy", "commander"}:
        raise ValueError("Format must be legacy or commander.")
    agent_id = str(payload.get("agent_id", "")).strip()
    deck_id = str(payload.get("deck_id", "")).strip()
    if not agent_id or not deck_id:
        raise ValueError("Choose the agent and the deck to benchmark.")
    raw_opponents = payload.get("opponents")
    if not isinstance(raw_opponents, list) or not 1 <= len(raw_opponents) <= MAX_OPPONENTS:
        raise ValueError(f"Choose between 1 and {MAX_OPPONENTS} opponents.")
    opponents: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_opponents, start=1):
        if not isinstance(raw, dict):
            raise ValueError("Each opponent must be an object.")
        opponent_deck = str(raw.get("deck_id", "")).strip()
        baseline = raw.get("baseline")
        if not opponent_deck:
            raise ValueError(f"Opponent {index}: choose a deck.")
        if baseline is not None and baseline not in BASELINES:
            raise ValueError(f"Opponent {index}: baseline must be random or reference.")
        opponent_agent = None if baseline else str(raw.get("agent_id", "")).strip()
        if baseline is None and not opponent_agent:
            raise ValueError(f"Opponent {index}: choose an agent or a baseline.")
        opponents.append(
            {
                "id": f"o{index}",
                "kind": baseline or "agent",
                "agentId": opponent_agent,
                "deckId": opponent_deck,
                "matches": raw.get("matches"),
            }
        )
    per_opponent = _integer(
        payload.get("matches_per_opponent", DEFAULT_MATCHES_PER_OPPONENT),
        "Matches per opponent",
        1,
        MAX_MATCHES_PER_OPPONENT,
    )
    for opponent in opponents:
        default = (
            min(RANDOM_CHECK_MATCHES, per_opponent)
            if opponent["kind"] == "random"
            else per_opponent
        )
        opponent["matches"] = _integer(
            default if opponent["matches"] is None else opponent["matches"],
            f"Matches against opponent {opponent['id']}",
            1,
            MAX_MATCHES_PER_OPPONENT,
        )
    # A benchmark measures decisions, not reflexes: give agents the standard
    # 5 s budget instead of the 500 ms realtime one, so a slow decision is
    # never replaced by the Engine's random fallback. "1s" adds no pacing.
    settings = local_play_settings(
        {**payload, "ai_speed": payload.get("ai_speed", "1s")}, seats=2, has_human=False
    )
    matches = [
        {
            "id": f"{opponent['id']}-m{number:03d}",
            "opponentId": opponent["id"],
            # Alternate who opens game 1 so play/draw does not bias the result.
            "subjectStarts": number % 2 == 1,
            "status": "ready",
            "attempts": [],
        }
        for opponent in opponents
        for number in range(1, opponent["matches"] + 1)
    ]
    return {
        "schemaVersion": SCHEMA_VERSION,
        "id": uuid.uuid4().hex[:12],
        "name": str(payload.get("name") or "Benchmark").strip()[:80] or "Benchmark",
        "format": game_format,
        "engineUrl": str(payload.get("engine_url", "http://127.0.0.1:8787")),
        "subject": {"agentId": agent_id, "deckId": deck_id},
        "comparisonId": payload.get("comparison_id"),
        "opponents": opponents,
        "matchesPerOpponent": per_opponent,
        "parallelMatches": _integer(
            payload.get("parallel_matches", DEFAULT_PARALLEL_MATCHES),
            "Parallel matches",
            1,
            MAX_PARALLEL_MATCHES,
        ),
        "playSettings": settings,
        "matches": matches,
        "activeJobs": [],
        "status": "running",
        "error": None,
        "createdAt": now(),
        "updatedAt": now(),
    }


def _deck_name(policy: dict[str, Any], deck_id: str) -> str | None:
    for deck in policy.get("decks", []):
        if isinstance(deck, dict) and deck.get("id") == deck_id:
            return str(deck.get("name") or "") or None
    return None


def ensure_baseline_agent(
    root: Path, kind: str, game_format: str, deck_ids: list[str]
) -> dict[str, Any]:
    """Create or extend the shared random/reference baseline agent for a format.

    The batch runner only plays programmatic agents with their own decks, so a
    baseline is an ordinary agent that is tagged, reused across benchmarks
    and given every deck it is asked to pilot.
    """
    from .agent_studio import create_agent, find_agent, update_agent

    registry_path = root / ".deepdeck" / "benchmarks" / "baselines.json"
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        registry = {}
    key = f"{game_format}:{kind}"
    agent_id = registry.get(key)
    policy: dict[str, Any] | None = None
    if isinstance(agent_id, str):
        try:
            _, policy = find_agent(root, agent_id)
        except (OSError, ValueError):
            policy = None
    if policy is None:
        policy = create_agent(
            root,
            {
                "name": BASELINE_NAMES[kind],
                "format": game_format,
                "profile": "balanced",
                "deckVersionIds": list(dict.fromkeys(deck_ids)),
                "tags": ["baseline", f"baseline-{kind}"],
                "description": (
                    "Benchmark baseline that plays a random legal action."
                    if kind == "random"
                    else "Benchmark baseline: the default reference agent, untuned."
                ),
                "revisionReason": "Benchmark baseline created.",
            },
        )
        if kind == "random":
            directory, _ = find_agent(root, policy["id"])
            (directory / "agent.py").write_text(RANDOM_AGENT_SOURCE, encoding="utf-8")
            (directory / "revisions" / "revision-0001.py").write_text(
                RANDOM_AGENT_SOURCE, encoding="utf-8"
            )
        registry[key] = policy["id"]
        registry_path.parent.mkdir(parents=True, exist_ok=True)
        registry_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")
        return policy
    known = [str(value) for value in policy.get("deckVersionIds", [])]
    missing = [deck for deck in deck_ids if deck not in known]
    if missing:
        policy = update_agent(
            root,
            policy["id"],
            {
                "deckVersionIds": [*known, *dict.fromkeys(missing)],
                "revisionReason": "Benchmark baseline learned new decks.",
            },
        )
    return policy


class BenchmarkService:
    """Dispatch benchmark matches as parallel one-match batch jobs.

    A failed match is recorded as an error and never as a loss; the rest of
    the benchmark keeps playing. State persists after every change.
    """

    def __init__(self, root: Path, manager: Any) -> None:
        self.root, self.manager = root, manager
        self.path = root / ".deepdeck" / "learner.db"
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS local_benchmarks (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS local_benchmark_comparisons (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            for key, value in db.execute("SELECT id, payload FROM local_benchmarks").fetchall():
                b = json.loads(value)
                if b["status"] in {"running", "stopping"}:
                    # Never relaunch work on startup; matches left mid-flight
                    # are recorded as errors, not losses.
                    for match in b["matches"]:
                        if match["status"] == "playing":
                            match["status"] = "error"
                            match["attempts"].append({"error": "Application restarted."})
                    b.update(status="stopped", activeJobs=[], error="Application restarted.")
                    db.execute(
                        "UPDATE local_benchmarks SET payload=? WHERE id=?", (json.dumps(b), key)
                    )

    def _save(self, b: dict[str, Any]) -> None:
        b["updatedAt"] = now()
        b.pop("summary", None)
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT OR REPLACE INTO local_benchmarks VALUES (?, ?)", (b["id"], json.dumps(b))
            )

    def get(self, key: str) -> dict[str, Any]:
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT payload FROM local_benchmarks WHERE id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("Benchmark not found.")
        b: dict[str, Any] = json.loads(row[0])
        b["summary"] = summarize(b)
        return b

    def list(self) -> list[dict[str, Any]]:
        with sqlite3.connect(self.path) as db:
            values = [
                json.loads(row[0]) for row in db.execute("SELECT payload FROM local_benchmarks")
            ]
        for b in values:
            b["summary"] = summarize(b)
        return sorted(values, key=lambda b: b["createdAt"], reverse=True)

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        from .agent_studio import find_agent

        b = create_benchmark(payload)
        _, policy = find_agent(self.root, b["subject"]["agentId"])
        self._check(policy, b["subject"]["deckId"], b["format"], "The benchmarked agent")
        b["subject"].update(
            agentName=policy.get("name"),
            agentRevision=policy.get("revision"),
            deckName=_deck_name(policy, b["subject"]["deckId"]),
        )
        for kind in BASELINES:
            decks = [o["deckId"] for o in b["opponents"] if o["kind"] == kind]
            if decks:
                baseline = ensure_baseline_agent(self.root, kind, b["format"], decks)
                for opponent in b["opponents"]:
                    if opponent["kind"] == kind:
                        opponent["agentId"] = baseline["id"]
        for opponent in b["opponents"]:
            _, policy = find_agent(self.root, opponent["agentId"])
            self._check(policy, opponent["deckId"], b["format"], f"Opponent {opponent['id']}")
            opponent.update(
                agentName=policy.get("name"),
                agentRevision=policy.get("revision"),
                deckName=_deck_name(policy, opponent["deckId"]),
            )
        with self.lock:
            self._save(b)
            self._start()
        b["summary"] = summarize(b)
        return b

    @staticmethod
    def _check(policy: dict[str, Any], deck_id: str, game_format: str, label: str) -> None:
        if policy.get("format") != game_format:
            raise ValueError(f"{label} does not play {game_format}.")
        if deck_id not in policy.get("deckVersionIds", []):
            raise ValueError(f"{label}: choose a deck this agent masters.")

    def stop(self, key: str) -> dict[str, Any]:
        with self.lock:
            b = self.get(key)
            if b["status"] != "running":
                raise ValueError("This benchmark is not running.")
            # Running matches finish and count; nothing new is dispatched.
            b["status"] = "stopping" if b["activeJobs"] else "stopped"
            self._save(b)
            self._start()
            return self.get(key)

    def create_comparison(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Benchmark 2 to 4 decks with one pilot on identical opponents and seeds."""
        from .agent_studio import find_agent, update_agent

        deck_ids = payload.get("deck_ids")
        if (
            not isinstance(deck_ids, list)
            or not 2 <= len(deck_ids) <= 4
            or len({str(d) for d in deck_ids}) != len(deck_ids)
        ):
            raise ValueError("Compare between 2 and 4 different decks; the first is the base.")
        deck_ids = [str(d).strip() for d in deck_ids]
        agent_id = str(payload.get("agent_id", "")).strip()
        _, policy = find_agent(self.root, agent_id)
        missing = [d for d in deck_ids if d not in policy.get("deckVersionIds", [])]
        if missing:
            # The same pilot must play every version; learning a deck does not
            # change how the agent plays.
            update_agent(
                self.root,
                agent_id,
                {
                    "deckVersionIds": [*policy.get("deckVersionIds", []), *missing],
                    "revisionReason": "Added deck versions for a benchmark comparison.",
                },
            )
        seed = payload.get("seed")
        if seed is None:
            seed = secrets.randbelow(2**31)
        parallel = _integer(
            payload.get("parallel_matches", DEFAULT_PARALLEL_MATCHES),
            "Parallel matches",
            1,
            MAX_PARALLEL_MATCHES,
        )
        comparison_id = uuid.uuid4().hex[:12]
        name = str(payload.get("name") or "Deck comparison").strip()[:80] or "Deck comparison"
        benchmarks = []
        for index, deck_id in enumerate(deck_ids):
            benchmarks.append(
                self.create(
                    {
                        **payload,
                        "name": f"{name} · {'base' if index == 0 else f'variant {index}'}",
                        "deck_id": deck_id,
                        "seed": seed,
                        # Share the machine between the decks so they progress
                        # together and can be compared at any time.
                        "parallel_matches": max(1, parallel // len(deck_ids)),
                        "comparison_id": comparison_id,
                    }
                )
            )
        comparison = {
            "schemaVersion": "deepdeck-benchmark-comparison/v1",
            "id": comparison_id,
            "name": name,
            "agentId": agent_id,
            "deckIds": deck_ids,
            "benchmarkIds": [b["id"] for b in benchmarks],
            "seed": seed,
            "createdAt": now(),
        }
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT INTO local_benchmark_comparisons VALUES (?, ?)",
                (comparison_id, json.dumps(comparison)),
            )
        return self.get_comparison(comparison_id)

    def get_comparison(self, key: str) -> dict[str, Any]:
        with sqlite3.connect(self.path) as db:
            row = db.execute(
                "SELECT payload FROM local_benchmark_comparisons WHERE id=?", (key,)
            ).fetchone()
        if row is None:
            raise KeyError("Comparison not found.")
        comparison: dict[str, Any] = json.loads(row[0])
        benchmarks = [self.get(benchmark_id) for benchmark_id in comparison["benchmarkIds"]]
        base = benchmarks[0]
        statuses = {b["status"] for b in benchmarks}
        comparison["status"] = (
            "running"
            if statuses & {"running", "stopping"}
            else "completed"
            if statuses == {"completed"}
            else "stopped"
        )
        comparison["decks"] = [
            {
                "deckId": b["subject"]["deckId"],
                "deckName": b["subject"].get("deckName"),
                "benchmarkId": b["id"],
                "status": b["status"],
                "summary": b["summary"],
            }
            for b in benchmarks
        ]
        comparison["variants"] = [
            {
                "deckId": b["subject"]["deckId"],
                "deckName": b["subject"].get("deckName"),
                "againstBase": compare_benchmarks(base, b),
            }
            for b in benchmarks[1:]
        ]
        return comparison

    def list_comparisons(self) -> builtins.list[dict[str, Any]]:
        with sqlite3.connect(self.path) as db:
            keys = [row[0] for row in db.execute("SELECT id FROM local_benchmark_comparisons")]
        values = [self.get_comparison(key) for key in keys]
        return sorted(values, key=lambda c: c["createdAt"], reverse=True)

    def stop_comparison(self, key: str) -> dict[str, Any]:
        comparison = self.get_comparison(key)
        for deck in comparison["decks"]:
            if deck["status"] == "running":
                self.stop(deck["benchmarkId"])
        return self.get_comparison(key)

    def _start(self) -> None:
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True, name="local-benchmarks")
            self.thread.start()

    def _run(self) -> None:
        while True:
            with self.lock:
                active = [b for b in self.list() if b["status"] in {"running", "stopping"}]
                if not active:
                    self.thread = None
                    return
                for b in active:
                    self.tick(b)
            threading.Event().wait(1)

    def tick(self, b: dict[str, Any]) -> None:
        matches = {m["id"]: m for m in b["matches"]}
        playing: list[dict[str, str]] = []
        for active in b["activeJobs"]:
            match = matches[active["matchId"]]
            job = self.manager.get(active["jobId"])
            if job and job["status"] in {"running", "queued"}:
                if self._overdue(b, job):
                    self.manager.stop(job["id"])
                    match["status"] = "error"
                    match["attempts"].append(
                        {"jobId": job["id"], "error": "Worker exceeded the match safety limit."}
                    )
                    continue
                playing.append(active)
                continue
            details = (job or {}).get("details") or {}
            if not job or job["status"] != "completed" or details.get("completed") != 1:
                logs = (job or {}).get("logs") or ["The match stopped without a result."]
                match["status"] = "error"
                match["attempts"].append(
                    {
                        "jobId": (job or {}).get("id"),
                        "error": logs[-1],
                        "replayId": details.get("replayId"),
                    }
                )
                continue
            match.update(
                status="done",
                result={
                    "winner": details.get("winner"),
                    "rounds": details.get("rounds") or [],
                    "winsByPlayerId": details.get("winsByPlayerId"),
                    "replayId": details.get("replayId"),
                },
            )
        b["activeJobs"] = playing
        if b["status"] == "running":
            for match in b["matches"]:
                if len(playing) >= b["parallelMatches"]:
                    break
                if match["status"] != "ready":
                    continue
                try:
                    job = self._dispatch(b, match)
                except Exception as error:  # noqa: BLE001 - reported on the benchmark
                    # A job that cannot even start (Engine down, deck gone)
                    # would fail every match: stop instead of burning them.
                    match["status"] = "ready"
                    b.update(status="stopping", error=str(error))
                    break
                playing.append({"jobId": job["id"], "matchId": match["id"]})
        b["activeJobs"] = playing
        if not playing:
            if b["status"] == "stopping":
                b["status"] = "stopped"
            elif not any(m["status"] == "ready" for m in b["matches"]):
                b["status"] = "completed"
        self._save(b)

    @staticmethod
    def _overdue(b: dict[str, Any], job: dict[str, Any]) -> bool:
        started = job.get("started_at")
        limit = b["playSettings"]["matchTimeoutSeconds"]
        if not started or limit is None:
            return False
        elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds()
        return bool(elapsed > limit + 60)

    def _dispatch(self, b: dict[str, Any], match: dict[str, Any]) -> dict[str, Any]:
        opponent = next(o for o in b["opponents"] if o["id"] == match["opponentId"])
        settings = b["playSettings"]
        index = b["matches"].index(match)
        seed = (settings["firstSeed"] + index * 1009 + len(match["attempts"])) % (2**31)
        job: dict[str, Any] = self.manager.create(
            {
                "kind": "playtest.batch",
                "format": b["format"],
                "games": 1,
                "seats": [
                    {
                        "kind": "agent",
                        "agent_id": b["subject"]["agentId"],
                        "deck_id": b["subject"]["deckId"],
                    },
                    {
                        "kind": "agent",
                        "agent_id": opponent["agentId"],
                        "deck_id": opponent["deckId"],
                    },
                ],
                "engine_url": b["engineUrl"],
                "seed": seed,
                "starting_seat": 1 if match["subjectStarts"] else 2,
                "ai_speed": settings["aiSpeed"],
                "max_turns": settings["maxTurns"],
                "match_timeout_seconds": settings["matchTimeoutSeconds"],
            }
        )
        match.update(status="playing", jobId=job["id"], seed=seed)
        return job
