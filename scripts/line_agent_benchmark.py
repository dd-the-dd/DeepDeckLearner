"""Benchmark the line agent against the Forge reference agent on a private Engine.

Three steps, all outside the live Learner (no database, no `.deepdeck` writes):

    prepare  compile every legacy deck of a scratch root through the Engine, and
             run the effect-graph line analysis once per deck (cached on disk)
    run      play best-of-three matches: line agent vs reference, or the
             reference against itself on the same seeds (control)
    report   win rates with 95% Wilson intervals and the lever diagnostics

    python scripts/line_agent_benchmark.py prepare --root SCRATCH/root --cache SCRATCH/cache \
        --engine-url http://127.0.0.1:8799 --analyze <deck ids...>
    python scripts/line_agent_benchmark.py run --cache SCRATCH/cache --engine-url ... \
        --matchup A:B --matches 20 --mode line --out SCRATCH/results-line.jsonl
    python scripts/line_agent_benchmark.py report SCRATCH/results-line.jsonl SCRATCH/results-control.jsonl

`--root` is a scratch copy of `.deepdeck/decks` (plus the rule caches): the
Learner's deck snapshots are compiled with the same code as playtest batches.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import pickle
import random
import sys
import time
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from deepdeck_agent import (
    Agent,
    AgentRunner,
    Decision,
    DecisionResponse,
    Game,
    PlaySpeed,
    ServerTarget,
)
from deepdeck_agent.protocol import DecisionResolvedRequest

from deepdeck_examples.configuration import forge_reference_config
from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.line_agent import (
    LEVERS,
    LineAgent,
    LineLibrary,
    deck_counts,
    line_card_weights,
    mulligan_baseline,
)
from deepdeck_examples.session_errors import engine_error, recovered_error

FORMAT = "legacy"
GRAPH_FIELDS = ("name", "typeLine", "manaCost", "power", "toughness", "rules", "isSideboard")
POLL_SECONDS = 0.25
MAX_TURNS = 25
"""A game reaching this turn ends as a draw (the Engine's `maxTurns`): boards past it stall the
Engine for seconds per decision and decide little the levers are about."""


# -- prepare ---------------------------------------------------------------------------------


def _analyse(cards: list[dict[str, Any]]) -> dict[str, Any]:
    from deepdeck_examples.effect_graph import build_effect_graph
    from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
    from deepdeck_examples.effect_graph.hands import HandEvaluator
    from deepdeck_examples.effect_graph.lines import run_lines

    graph = build_effect_graph([{k: c.get(k) for k in GRAPH_FIELDS} for c in cards])
    found = chains(GraphIndex(graph))
    result: dict[str, Any] = {}
    for key, on_the_play in (("play", True), ("draw", False)):
        search, lines, _ = run_lines(graph, chains=found, on_the_play=on_the_play)
        baselines: dict[int, list[float]] = {}
        if lines:
            evaluator = HandEvaluator(search, lines[:8])
            # P(some line online by T) after a mulligan to each size, in the keep rule's own units
            # (`HandEvaluator.baseline` reads P(opponent dead by T), a later turn).
            for size in (6, 5, 4):
                baselines[size] = mulligan_baseline(evaluator, size)
        result[key] = {"search": search, "lines": lines, "baselines": baselines}
    return result


def prepare(arguments: argparse.Namespace) -> None:
    from deepdeck_learner import deck_legality
    from deepdeck_learner.jobs import JobManager

    root: Path = arguments.root.resolve()
    cache: Path = arguments.cache.resolve()
    (cache / "cards").mkdir(parents=True, exist_ok=True)
    (cache / "lines").mkdir(parents=True, exist_ok=True)
    manager = JobManager(root)
    pool_path = cache / "pool.json"
    pool: dict[str, Any] = json.loads(pool_path.read_text("utf-8")) if pool_path.is_file() else {}
    snapshots = sorted((root / ".deepdeck" / "decks").glob("*.json"))
    for path in snapshots:
        snapshot = json.loads(path.read_text("utf-8"))
        if snapshot.get("format") != FORMAT or path.stem in pool and not arguments.refresh:
            continue
        try:
            name, cards = manager._cached_playtest_deck(path.stem, FORMAT)
            cards = manager._refresh_playtest_deck_rules(arguments.engine_url, path.stem, cards)
            # As local batches do: the copy a match plays (banned cards, sideboard size).
            cards = deck_legality.playable(root, cards, FORMAT)
        except Exception as error:  # a broken snapshot stays out of the pool
            print(f"skip {path.stem}: {error}", flush=True)
            continue
        (cache / "cards" / f"{path.stem}.json").write_text(json.dumps(cards), "utf-8")
        started = time.monotonic()
        try:
            analysis = _analyse(cards)
        except Exception as error:
            print(f"analysis failed for {path.stem}: {error}", flush=True)
            analysis = None
        weights = line_card_weights(analysis["play"]["lines"]) if analysis else {}
        pool[path.stem] = {
            "name": str(snapshot.get("name", path.stem)),
            "version": snapshot.get("version"),
            "main": deck_counts(cards),
            "lineWeights": weights,
            "analysisSeconds": round(time.monotonic() - started, 1),
        }
        if analysis and path.stem in set(arguments.analyze):
            with (cache / "lines" / f"{path.stem}.pkl").open("wb") as handle:
                pickle.dump(analysis, handle)
        pool_path.write_text(json.dumps(pool, indent=1, ensure_ascii=False), "utf-8")
        print(f"{path.stem} {name}: {len(weights)} weighted cards in"
              f" {pool[path.stem]['analysisSeconds']} s", flush=True)
    for version_id in arguments.analyze:
        target = cache / "lines" / f"{version_id}.pkl"
        if target.is_file() and not arguments.refresh:
            continue
        cards = json.loads((cache / "cards" / f"{version_id}.json").read_text("utf-8"))
        with target.open("wb") as handle:
            pickle.dump(_analyse(cards), handle)
        print(f"analysed {version_id}", flush=True)


# -- run -------------------------------------------------------------------------------------


class Probe(Agent):
    """Times every decision and counts mulligans per game; changes nothing.

    A best-of-three match is one agent context: a game starts at its first
    mulligan decision (request id ending in ":0")."""

    def __init__(self, delegate: Agent) -> None:
        self.delegate = delegate
        self.times: dict[str, list[float]] = defaultdict(list)
        self.mulligans: list[int] = []
        self.turns: list[int] = []
        self.fallbacks = 0

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        await self.delegate.on_game_start(game, known_deck)

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        await self.delegate.analyze_starting_situation(observation, known_deck)

    async def on_observation(self, game: Game) -> None:
        if self.turns:
            self.turns[-1] = max(self.turns[-1], game.turn)
        await self.delegate.on_observation(game)

    async def on_game_end(self, outcome: dict[str, object]) -> None:
        await self.delegate.on_game_end(outcome)

    async def on_decision_resolved(self, result: DecisionResolvedRequest) -> None:
        if result.fallback_reason:
            self.fallbacks += 1
        await self.delegate.on_decision_resolved(result)

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        if decision.kind == "mulligan" and decision.request_id.endswith(":0"):
            self.mulligans.append(0)
            self.turns.append(0)
        started = time.perf_counter()
        response = await self.delegate.make_decision(decision)
        self.times[decision.kind].append(time.perf_counter() - started)
        if decision.kind == "mulligan" and self.mulligans:
            action = next((a for a in decision.actions if a.id == response.action_id), None)
            if action is not None and action.kind == "takeMulligan":
                self.mulligans[-1] += 1
        return response


def _runner(agent: Agent, engine_url: str, name: str) -> AgentRunner:
    config = replace(forge_reference_config("balanced"),
                     agent_id=f"com.deepdeckleague.bench.{name}.{uuid.uuid4().hex[:8]}")
    return AgentRunner(agent=agent, config=config, target=ServerTarget.local(engine_url),
                       speed=PlaySpeed.SECONDS_10)


async def _play(spec: dict[str, Any]) -> dict[str, Any]:
    cache = Path(spec["cache"])
    library = LineLibrary(cache)
    line_mode = spec["mode"] != "control"
    subject: Agent = LineAgent(library, levers=spec.get("levers") or tuple(LEVERS)) if line_mode \
        else ForgeReferenceAgent()
    if line_mode:
        # The analysis is computed before the match (prepare); load it before the clock starts.
        for on_the_play in (True, False):
            side = library.side(spec["subjectDeck"], on_the_play)
            if side is not None:
                side.evaluator  # noqa: B018 - builds the hand evaluator once
    probes = [Probe(subject), Probe(ForgeReferenceAgent())]
    runners = [_runner(p, spec["engineUrl"], f"seat{i}") for i, p in enumerate(probes)]
    tasks = [asyncio.create_task(r.serve()) for r in runners]
    decks = [spec["subjectDeck"], spec["opponentDeck"]]
    started = time.monotonic()
    try:
        await asyncio.gather(*(r.wait_until_connected(timeout=60) for r in runners))
        players = []
        for index, deck_id in enumerate(decks, start=1):
            cards = json.loads((cache / "cards" / f"{deck_id}.json").read_text("utf-8"))
            players.append({"id": f"batch-seat-{index}", "name": f"seat {index}",
                            "startingLife": 20, "cards": cards})
        payload = {
            "setup": {"openingHandSize": 7, "startingPlayer": 0 if spec["subjectStarts"] else 1,
                      "players": players},
            "seed": spec["seed"], "gameMode": FORMAT, "maxTurns": int(spec.get("maxTurns") or 200),
            "humanPlayerIds": [],
            "aiControllerByPlayerId": {f"batch-seat-{i}": r.controller_id
                                       for i, r in enumerate(runners, start=1)},
            "recordAnalytics": False, "mulliganEnabled": True, "freeMulligans": 0,
        }
        async with httpx.AsyncClient(base_url=spec["engineUrl"], timeout=45) as client:
            response = await client.post("/game/sessions", json=payload)
            response.raise_for_status()
            view = response.json()
            session_id = view["sessionId"]
            try:
                deadline = time.monotonic() + spec["timeout"]
                from deepdeck_examples.local_batch import RoundLog, _terminal, _winner
                rounds = RoundLog()
                turns: dict[int, int] = {}

                trace: list[Any] = []

                def note(view: dict[str, Any]) -> None:
                    rounds.observe(view)
                    match_state = view.get("matchState") or {}
                    number = int(match_state.get("gameNumber") or 1)
                    turn = (view.get("state") or {}).get("turnNumber")
                    point = [number, turn, match_state.get("phase"), match_state.get("winsByPlayerId")]
                    if not trace or trace[-1][:3] != point[:3]:
                        trace.append(point)
                    if isinstance(turn, int):
                        turns[number] = max(turns.get(number, 0), turn)

                note(view)
                while not _terminal(view):
                    if time.monotonic() > deadline:
                        raise TimeoutError("match timeout")
                    await asyncio.sleep(POLL_SECONDS)
                    view = (await client.get(f"/game/sessions/{session_id}")).json()
                    note(view)
                winner = _winner(view)
                games = rounds.finish(view)
                # The Engine's turn limit ends the session, not just the game: the capped game is
                # a draw and the match is scored on the games played.
                state = view.get("state") or {}
                number = int((view.get("matchState") or {}).get("gameNumber") or 1)
                if state.get("status") == "turnLimitReached" and len(games) < number:
                    games.append({"gameNumber": number, "winnerPlayerId": None, "turnLimit": True})
                for game in games:
                    # The session view's turn number is not live; the agents' observations are.
                    index = game["gameNumber"] - 1
                    seen = [p.turns[index] for p in probes if index < len(p.turns)]
                    game["turn"] = max(seen) if seen else turns.get(game["gameNumber"])
                    for seat, probe in enumerate(probes, start=1):
                        index = game["gameNumber"] - 1
                        game[f"mulligans{seat}"] = probe.mulligans[index] if index < len(probe.mulligans) else None
            finally:
                await client.delete(f"/game/sessions/{session_id}")
        if error := engine_error(view):
            raise RuntimeError(error[:500])
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    line_stats = getattr(subject, "stats", None)
    return {
        **{k: v for k, v in spec.items() if k not in {"cache", "engineUrl"}},
        "winner": winner,
        "recoveredError": recovered_error(view),
        **match_result(games),
        "rounds": games,
        "trace": trace[-12:],
        "seconds": round(time.monotonic() - started, 1),
        "probes": [{"fallbacks": p.fallbacks,
                    "times": {k: [round(sum(v), 4), len(v), round(max(v), 4)] for k, v in p.times.items()}}
                   for p in probes],
        "lineStats": line_stats.as_dict() if line_stats is not None else None,
    }


def match_result(games: list[dict[str, Any]]) -> dict[str, Any]:
    """Scored by games won (a drawn game counts for neither); equal = a drawn match."""
    mine = sum(g["winnerPlayerId"] == "batch-seat-1" for g in games)
    theirs = sum(g["winnerPlayerId"] == "batch-seat-2" for g in games)
    return {"subjectWon": mine > theirs, "subjectDrew": mine == theirs,
            "drawnGames": sum(g["winnerPlayerId"] is None for g in games)}


def _play_sync(spec: dict[str, Any]) -> dict[str, Any]:
    try:
        return asyncio.run(_play(spec))
    except Exception as error:
        return {**{k: v for k, v in spec.items() if k not in {"cache", "engineUrl"}},
                "error": f"{type(error).__name__}: {error}"[:500]}


def mode_name(mode: str, levers: list[str] | None) -> str:
    """`line` with every lever on, `line:<lever>+...` with some only, `control`."""
    if mode == "control" or not levers or set(levers) == LEVERS:
        return mode
    return "line:" + "+".join(sorted(levers))


def match_specs(matchups: list[tuple[str, str]], matches: int, seed: int, mode: str,
                cache: Path, engine_url: str, timeout: float,
                levers: list[str] | None = None, max_turns: int = MAX_TURNS) -> list[dict[str, Any]]:
    """Half the matches with the subject on deck A, half on deck B; the starter alternates.
    The seeds depend on the index only: every mode plays the same deals."""
    specs = []
    for a, b in matchups:
        for index in range(matches):
            on_a = index < matches // 2
            specs.append({
                "matchup": f"{a}:{b}", "index": index, "mode": mode_name(mode, levers),
                "levers": sorted(levers) if levers and mode != "control" else None,
                "subjectDeck": a if on_a else b, "opponentDeck": b if on_a else a,
                "subjectStarts": index % 2 == 0, "seed": seed + 1000 * index,
                "cache": str(cache), "engineUrl": engine_url, "timeout": timeout, "maxTurns": max_turns,
            })
    return specs


def run(arguments: argparse.Namespace) -> None:
    matchups = [tuple(item.split(":")) for item in arguments.matchup]
    levers = [x for x in arguments.levers.split(",") if x] if arguments.levers else None
    specs = match_specs(matchups, arguments.matches, arguments.seed, arguments.mode,  # type: ignore[arg-type]
                        arguments.cache.resolve(), arguments.engine_url, arguments.timeout, levers,
                        arguments.max_turns)
    out: Path = arguments.out
    done = set()
    if out.is_file():
        for line in out.read_text("utf-8").splitlines():
            row = json.loads(line)
            if "error" not in row:
                done.add((row["mode"], row["matchup"], row["index"]))
    specs = [s for s in specs if (s["mode"], s["matchup"], s["index"]) not in done]
    print(f"{len(specs)} matches to play ({len(done)} already done)", flush=True)
    with ProcessPoolExecutor(arguments.parallel) as pool, out.open("a", encoding="utf-8") as handle:
        for row in pool.map(_play_sync, specs):
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            status = row.get("error") or ("win" if row["subjectWon"] else "draw" if row.get("subjectDrew")
                                          else "loss")
            print(f"{row['matchup'][:17]} #{row['index']} {row['mode']} {status}"
                  f" {row.get('seconds', '')}s", flush=True)


# -- report ----------------------------------------------------------------------------------


def wilson(wins: float, total: int, z: float = 1.96) -> tuple[float, float]:
    if not total:
        return 0.0, 1.0
    p = wins / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _summary(rows: list[dict[str, Any]], families: dict[str, str]) -> dict[str, Any]:
    ok = [r for r in rows if "error" not in r]
    wins = sum(r["subjectWon"] for r in ok)
    draws = sum(bool(r.get("subjectDrew")) for r in ok)
    low, high = wilson(wins, len(ok))
    games = [(r, g) for r in ok for g in r["rounds"]]
    mulls = [g["mulligans1"] for _, g in games if g.get("mulligans1") is not None]
    win_turns = [g["turn"] for _, g in games if g["winnerPlayerId"] == "batch-seat-1" and g.get("turn")]
    game_wins = sum(g["winnerPlayerId"] == "batch-seat-1" for _, g in games)

    def mean_ms(seat: int) -> float:
        total = sum(v[0] for r in ok for v in r["probes"][seat]["times"].values())
        count = sum(v[1] for r in ok for v in r["probes"][seat]["times"].values())
        return 1000 * total / count if count else 0.0

    levers: Counter[str] = Counter()
    # Inference, per match, by family (saved copies and near-identical lists are one deck): the
    # family on top at the end, and the game-1 turn it first became the opponent's.
    inference: dict[str, Any] = {"matches": 0, "familyTop": 0, "familyFirstTurns": [], "neverRight": 0}

    def family(deck_id: str | None) -> str | None:
        return families.get(deck_id, deck_id) if deck_id else None

    for r in ok:
        stats = r.get("lineStats") or {}
        levers.update(stats.get("counters", {}))
        histories = [g["history"] for g in stats.get("inference", []) if g.get("history")]
        if not stats:
            continue
        inference["matches"] += 1
        truth = family(r["opponentDeck"])
        final = histories[-1][-1]["top"] if histories else None
        inference["familyTop"] += bool(final) and family(final) == truth
        game1 = (stats.get("inference") or [{}])[0].get("history") or []
        first_family = next((h["turn"] for h in game1 if family(h["top"]) == truth), None)
        if first_family is not None:
            inference["familyFirstTurns"].append(first_family)
        else:
            inference["neverRight"] += 1
    return {
        "matches": len(ok), "errors": len(rows) - len(ok), "wins": wins, "draws": draws,
        "drawnGames": sum(g["winnerPlayerId"] is None for _, g in games),
        "winRate": wins / len(ok) if ok else 0.0, "ci": (low, high),
        "games": len(games), "gameWins": game_wins,
        "mulliganRate": sum(m > 0 for m in mulls) / len(mulls) if mulls else 0.0,
        "mulligansPerGame": sum(mulls) / len(mulls) if mulls else 0.0,
        "avgWinTurn": sum(win_turns) / len(win_turns) if win_turns else None,
        "subjectMs": mean_ms(0), "referenceMs": mean_ms(1),
        "fallbacks": sum(r["probes"][0]["fallbacks"] for r in ok),
        "levers": dict(levers), "inference": inference,
    }


def report(arguments: argparse.Namespace) -> None:
    pool = json.loads((arguments.cache / "pool.json").read_text("utf-8"))
    families = LineLibrary(pool=pool).families()
    out: dict[str, Any] = {}
    for path in arguments.results:
        rows = [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[(row["mode"], row["matchup"], row["subjectDeck"])].append(row)
            groups[(row["mode"], row["matchup"], "*")].append(row)
        for (mode, matchup, deck), items in sorted(groups.items()):
            label = pool.get(deck, {}).get("name", "all seats") if deck != "*" else "both seats"
            out[f"{mode}|{matchup}|{deck}"] = {"label": label, **_summary(items, families)}
    text = json.dumps(out, indent=1, default=str)
    if arguments.json:
        Path(arguments.json).write_text(text, "utf-8")
    for key, s in out.items():
        mode, matchup, _ = key.split("|")
        a, b = matchup.split(":")
        names = f"{pool.get(a, {}).get('name', a)[:22]} vs {pool.get(b, {}).get('name', b)[:22]}"
        avg = f"{s['avgWinTurn']:.1f}" if s["avgWinTurn"] else "-"
        print(f"{mode:20} {names:47} {s['label'][:24]:24} {s['wins']:2}/{s['matches']:2}"
              f" [{s['ci'][0]:.2f},{s['ci'][1]:.2f}] mull {s['mulliganRate']:.2f} winT {avg}"
              f" ms {s['subjectMs']:.1f}/{s['referenceMs']:.1f} err {s['errors']}")
    print(markdown(out, pool))


def markdown(out: dict[str, Any], pool: dict[str, Any]) -> str:
    """One row per mode, matchup and seat, next to the reference-vs-reference control on the
    same deck, seeds and starts when that run is given."""

    def cell(s: dict[str, Any] | None) -> str:
        if not s:
            return "-"
        drawn = f", {s['draws']} drawn" if s.get("draws") else ""
        return (f"{s['wins']}/{s['matches']} ({100 * s['winRate']:.0f}%, {100 * s['ci'][0]:.0f}-{100 * s['ci'][1]:.0f}"
                f"{drawn})")

    def value(s: dict[str, Any] | None, key: str, fmt: str) -> str:
        return format(s[key], fmt) if s and s.get(key) is not None else "-"

    def overrides(s: dict[str, Any]) -> str:
        levers = s.get("levers") or {}
        parts = [f"mull {levers.get('mulligan.override', 0)}/{levers.get('mulligan.decisions', 0)}"
                 f" (keep {levers.get('mulligan.override.keep', 0)}, mull {levers.get('mulligan.override.mulligan', 0)})",
                 f"bottom {levers.get('bottom.override', 0)}",
                 f"play {levers.get('play.override', 0) + levers.get('play.keepPiece', 0)}",
                 f"target {levers.get('target.override', 0) + levers.get('target.infeasibleSkipped', 0)}"]
        return ", ".join(parts)

    rows = ["| Mode | Matchup | Subject pilots | Subject won (95% CI) | Control won (95% CI)"
            " | Mulligan rate subject / control | Overrides | ms/decision subject / control | Errors |",
            "|---|---|---|---|---|---|---|---|---|"]
    for key in sorted(out, key=lambda k: (k.split("|")[1], k.split("|")[2], k.split("|")[0])):
        mode, matchup, deck = key.split("|")
        if mode == "control":
            continue
        s, control = out[key], out.get(f"control|{matchup}|{deck}")
        a, b = matchup.split(":")
        names = f"{pool.get(a, {}).get('name', a)} vs {pool.get(b, {}).get('name', b)}"
        rows.append(f"| {mode} | {names} | {s['label']} | {cell(s)} | {cell(control)}"
                    f" | {value(s, 'mulliganRate', '.0%')} / {value(control, 'mulliganRate', '.0%')}"
                    f" | {overrides(s)}"
                    f" | {value(s, 'subjectMs', '.1f')} / {value(control, 'subjectMs', '.1f')}"
                    f" | {s['errors']} |")
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--engine-url", default="http://127.0.0.1:8799")
    p.add_argument("--analyze", nargs="*", default=[])
    p.add_argument("--refresh", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--cache", type=Path, required=True)
    r.add_argument("--engine-url", default="http://127.0.0.1:8799")
    r.add_argument("--matchup", action="append", required=True, help="deckA:deckB")
    r.add_argument("--matches", type=int, default=20)
    r.add_argument("--mode", choices=("line", "control"), default="line")
    r.add_argument("--levers", help=f"comma-separated subset of {sorted(LEVERS)} (default: all)")
    r.add_argument("--seed", type=int, default=20261212)
    r.add_argument("--parallel", type=int, default=4)
    r.add_argument("--timeout", type=float, default=600)
    r.add_argument("--max-turns", type=int, default=MAX_TURNS)
    r.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("report")
    s.add_argument("results", nargs="+")
    s.add_argument("--cache", type=Path, required=True)
    s.add_argument("--json")
    arguments = parser.parse_args()
    {"prepare": prepare, "run": run, "report": report}[arguments.command](arguments)


if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    random.seed(0)
    main()
