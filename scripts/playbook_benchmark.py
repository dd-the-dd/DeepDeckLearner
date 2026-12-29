"""Benchmark the matchup playbook against the Forge reference agent on a private Engine.

Three steps, all outside the live Learner (no database, no `.deepdeck` writes):

    prepare  compile the playbooks of both decks of every pair (one generic per deck, one
             per opponent) from the compiled decks in `CACHE/cards/<deck id>.json`
    run      play best-of-three matches: the reference with its playbook against the
             plain reference, or the plain reference against itself (control)
    report   win rates with 95% Wilson intervals, draws, mulligans, overrides per lever
             and milliseconds per decision

    python scripts/playbook_benchmark.py prepare --cache SCRATCH/cache --pair A:B --pair A:C ...
    python scripts/playbook_benchmark.py run --cache SCRATCH/cache --engine-url ... \
        --matchup A:B --matches 10 --mode playbook --out SCRATCH/results-playbook.jsonl
    python scripts/playbook_benchmark.py report SCRATCH/results-*.jsonl --cache SCRATCH/cache

`CACHE/cards/<deck id>.json` holds the Engine-compiled cards of a deck as a local batch
plays them (legality trimmed); `CACHE/names.json`, optional, maps deck ids to names.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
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
from deepdeck_examples.session_errors import engine_error, recovered_error

FORMAT = "legacy"
POLL_SECONDS = 0.25
MAX_TURNS = 25
"""A game reaching this turn ends as a draw (the Engine's `maxTurns`)."""


# -- prepare ---------------------------------------------------------------------------------


def prepare(arguments: argparse.Namespace) -> None:
    """Both directions of every pair: deck A's playbook against B and B's against A (one pair of
    matchup reports serves both), and each deck's generic playbook."""
    from deepdeck_examples.playbook.sources import PlaybookCompiler, playbook_path

    cache: Path = arguments.cache.resolve()
    pairs = [tuple(item.split(":")) for item in arguments.pair]
    ids = sorted({d for pair in pairs for d in pair})
    decks = {d: json.loads((cache / "cards" / f"{d}.json").read_text("utf-8")) for d in ids}
    started = time.monotonic()
    compiler = PlaybookCompiler(decks, names=_names(cache),
                                log=lambda m: print(f"{time.monotonic() - started:6.0f}s {m}", flush=True))
    for a, b in pairs:
        for me, opponent in ((a, b), (b, a)):
            for other in (None, opponent):
                compiler.compile(me, other, playbook_path(cache / "playbooks" / me, me, other))


def _names(cache: Path) -> dict[str, str]:
    path = cache / "names.json"
    return json.loads(path.read_text("utf-8")) if path.is_file() else {}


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


def _subject(spec: dict[str, Any]) -> ForgeReferenceAgent:
    if spec["mode"] == "control":
        return ForgeReferenceAgent()
    from deepdeck_examples.playbook import PlaybookLibrary

    library = PlaybookLibrary.load(Path(spec["cache"]) / "playbooks" / spec["subjectDeck"])
    # The diagnostic pass (what the reference alone would choose) is timed apart from the decision.
    return ForgeReferenceAgent(playbook=library, playbook_diagnostics=True)


async def _play(spec: dict[str, Any]) -> dict[str, Any]:
    cache = Path(spec["cache"])
    subject = _subject(spec)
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

                def note(view: dict[str, Any]) -> None:
                    rounds.observe(view)
                    number = int((view.get("matchState") or {}).get("gameNumber") or 1)
                    turn = (view.get("state") or {}).get("turnNumber")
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
                # The Engine's turn limit ends the session: the capped game is a draw.
                state = view.get("state") or {}
                number = int((view.get("matchState") or {}).get("gameNumber") or 1)
                if state.get("status") == "turnLimitReached" and len(games) < number:
                    games.append({"gameNumber": number, "winnerPlayerId": None, "turnLimit": True})
                for game in games:
                    index = game["gameNumber"] - 1
                    seen = [p.turns[index] for p in probes if index < len(p.turns)]
                    game["turn"] = max(seen) if seen else turns.get(game["gameNumber"])
                    for seat, probe in enumerate(probes, start=1):
                        game[f"mulligans{seat}"] = probe.mulligans[index] if index < len(probe.mulligans) else None
            finally:
                await client.delete(f"/game/sessions/{session_id}")
        if error := engine_error(view):
            raise RuntimeError(error[:500])
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    playbook_stats = getattr(subject, "playbook_stats", None)
    stats = playbook_stats.as_dict() if playbook_stats is not None else None
    return {
        **{k: v for k, v in spec.items() if k not in {"cache", "engineUrl"}},
        "winner": winner,
        "recoveredError": recovered_error(view),
        **match_result(games),
        "rounds": games,
        "seconds": round(time.monotonic() - started, 1),
        "probes": [{"fallbacks": p.fallbacks,
                    "times": {k: [round(sum(v), 4), len(v), round(max(v), 4)] for k, v in p.times.items()}}
                   for p in probes],
        "playbookStats": stats,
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


def match_specs(matchups: list[tuple[str, str]], matches: int, seed: int, mode: str, cache: Path,
                engine_url: str, timeout: float, max_turns: int = MAX_TURNS) -> list[dict[str, Any]]:
    """Half the matches with the subject on deck A, half on deck B; the starter alternates.
    The seeds depend on the index only: every mode plays the same deals."""
    specs = []
    for a, b in matchups:
        for index in range(matches):
            on_a = index < matches // 2
            specs.append({
                "matchup": f"{a}:{b}", "index": index, "mode": mode,
                "subjectDeck": a if on_a else b, "opponentDeck": b if on_a else a,
                "subjectStarts": index % 2 == 0, "seed": seed + 1000 * index,
                "cache": str(cache), "engineUrl": engine_url, "timeout": timeout, "maxTurns": max_turns,
            })
    return specs


def run(arguments: argparse.Namespace) -> None:
    matchups = [tuple(item.split(":")) for item in arguments.matchup]
    specs = match_specs(matchups, arguments.matches, arguments.seed, arguments.mode,  # type: ignore[arg-type]
                        arguments.cache.resolve(), arguments.engine_url, arguments.timeout, arguments.max_turns)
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


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in rows if "error" not in r]
    wins = sum(r["subjectWon"] for r in ok)
    draws = sum(bool(r.get("subjectDrew")) for r in ok)
    low, high = wilson(wins, len(ok))
    games = [g for r in ok for g in r["rounds"]]
    mulls = [g["mulligans1"] for g in games if g.get("mulligans1") is not None]
    win_turns = [g["turn"] for g in games if g["winnerPlayerId"] == "batch-seat-1" and g.get("turn")]

    def mean_ms(seat: int) -> float:
        total = sum(v[0] for r in ok for v in r["probes"][seat]["times"].values())
        count = sum(v[1] for r in ok for v in r["probes"][seat]["times"].values())
        return 1000 * total / count if count else 0.0

    counters: Counter[str] = Counter()
    decision_seconds = 0.0
    decisions = 0
    diagnostic_seconds = 0.0
    for r in ok:
        stats = r.get("playbookStats") or {}
        counters.update(stats.get("counters", {}))
        decision_seconds += float(stats.get("decisionSeconds", 0.0))
        diagnostic_seconds += float(stats.get("diagnosticSeconds", 0.0))
        decisions += int(stats.get("decisions", 0))
    subject_ms = mean_ms(0)
    if decisions:
        # The probe's time includes the diagnostic pass; the decision itself is the rest.
        total_probe = sum(v[0] for r in ok for v in r["probes"][0]["times"].values())
        count_probe = sum(v[1] for r in ok for v in r["probes"][0]["times"].values())
        subject_ms = 1000 * (total_probe - diagnostic_seconds) / count_probe if count_probe else 0.0
    return {
        "matches": len(ok), "errors": len(rows) - len(ok), "wins": wins, "draws": draws,
        "drawnGames": sum(g["winnerPlayerId"] is None for g in games),
        "winRate": wins / len(ok) if ok else 0.0, "ci": (low, high),
        "games": len(games), "gameWins": sum(g["winnerPlayerId"] == "batch-seat-1" for g in games),
        "mulliganRate": sum(m > 0 for m in mulls) / len(mulls) if mulls else 0.0,
        "avgWinTurn": sum(win_turns) / len(win_turns) if win_turns else None,
        "subjectMs": subject_ms, "referenceMs": mean_ms(1),
        "playbookMs": 1000 * decision_seconds / decisions if decisions else None,
        "counters": dict(counters),
    }


def report(arguments: argparse.Namespace) -> None:
    names = _names(arguments.cache)
    out: dict[str, Any] = {}
    for path in arguments.results:
        rows = [json.loads(line) for line in Path(path).read_text("utf-8").splitlines() if line.strip()]
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[(row["mode"], row["matchup"], row["subjectDeck"])].append(row)
            groups[(row["mode"], row["matchup"], "*")].append(row)
        for (mode, matchup, deck), items in sorted(groups.items()):
            out[f"{mode}|{matchup}|{deck}"] = {"label": names.get(deck, "both seats"), **summary(items)}
    if arguments.json:
        Path(arguments.json).write_text(json.dumps(out, indent=1, default=str), "utf-8")
    print(markdown(out, names))


def markdown(out: dict[str, Any], names: dict[str, str]) -> str:
    def cell(s: dict[str, Any] | None) -> str:
        if not s:
            return "-"
        drawn = f", {s['draws']} drawn" if s.get("draws") else ""
        return f"{s['wins']}/{s['matches']} ({100 * s['winRate']:.0f}%, {100 * s['ci'][0]:.0f}-{100 * s['ci'][1]:.0f}{drawn})"

    def value(s: dict[str, Any] | None, key: str, fmt: str) -> str:
        return format(s[key], fmt) if s and s.get(key) is not None else "-"

    def overrides(s: dict[str, Any]) -> str:
        c = s.get("counters") or {}
        keys = sorted(k for k in c if k.startswith("override."))
        return ", ".join(f"{k.removeprefix('override.')} {c[k]}" for k in keys) or "-"

    rows = ["| Matchup | Subject pilots | Playbook won (95% CI) | Control won (95% CI) | Mulligan rate"
            " playbook / control | Overrides | ms/decision playbook / control |",
            "|---|---|---|---|---|---|---|"]
    for key in sorted(out, key=lambda k: (k.split("|")[1], k.split("|")[2] != "*", k.split("|")[2])):
        mode, matchup, deck = key.split("|")
        if mode == "control":
            continue
        s, control = out[key], out.get(f"control|{matchup}|{deck}")
        a, b = matchup.split(":")
        label = f"{names.get(a, a[:8])} vs {names.get(b, b[:8])}"
        rows.append(f"| {label} | {s['label']} | {cell(s)} | {cell(control)}"
                    f" | {value(s, 'mulliganRate', '.0%')} / {value(control, 'mulliganRate', '.0%')}"
                    f" | {overrides(s)}"
                    f" | {value(s, 'subjectMs', '.1f')} / {value(control, 'subjectMs', '.1f')} |")
    return "\n".join(rows)


def per_match(arguments: argparse.Namespace) -> None:
    """One row per match, playbook and control side by side on the same seed."""
    names = _names(arguments.cache)
    rows: dict[tuple[str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    for path in arguments.results:
        for line in Path(path).read_text("utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[(row["matchup"], row["index"])][row["mode"]] = row

    def ms(row: dict[str, Any], seat: int) -> str:
        times = row["probes"][seat]["times"].values()
        total, count = sum(v[0] for v in times), sum(v[1] for v in times)
        if seat == 0 and row.get("playbookStats"):
            total -= float(row["playbookStats"].get("diagnosticSeconds", 0.0))
        return f"{1000 * total / count:.1f}" if count else "-"

    def result(row: dict[str, Any] | None) -> str:
        if row is None:
            return "-"
        if "error" in row:
            return f"error: {row['error'][:60]}"
        games = row["rounds"]
        score = "".join("W" if g["winnerPlayerId"] == "batch-seat-1" else "L" if g["winnerPlayerId"] else "D"
                        for g in games)
        verdict = "win" if row["subjectWon"] else "draw" if row["subjectDrew"] else "loss"
        turns = "/".join(str(g.get("turn") or "?") for g in games)
        mulls = "/".join(str(g.get("mulligans1")) for g in games)
        return f"{verdict} {score} (turns {turns}; mulligans {mulls}; {ms(row, 0)} vs {ms(row, 1)} ms)"

    out = ["| Match | Pilot (starts) | Opponent | Playbook | Control | Overrides | Stats at last override |",
           "|---|---|---|---|---|---|---|"]
    for (_matchup, index), modes in sorted(rows.items()):
        any_row = next(iter(modes.values()))
        play = modes.get("playbook")
        counters = (play or {}).get("playbookStats", {}) or {}
        overrides = ", ".join(f"{k.removeprefix('override.')} {v}" for k, v in sorted(
            (counters.get("counters") or {}).items()) if k.startswith("override.")) or "-"
        trace = counters.get("trace") or []
        stats = json.dumps(trace[-1]["stats"]) if trace else "-"
        out.append(f"| {index} | {names.get(any_row['subjectDeck'], any_row['subjectDeck'][:8])}"
                   f" ({'yes' if any_row['subjectStarts'] else 'no'})"
                   f" | {names.get(any_row['opponentDeck'], any_row['opponentDeck'][:8])}"
                   f" | {result(play)} | {result(modes.get('control'))} | {overrides} | {stats} |")
    print("\n".join(out))
    print()
    decks = sorted({r["subjectDeck"] for m in rows.values() for r in m.values()})
    for deck in decks:
        path = arguments.cache / "playbooks" / deck / f"{deck}__generic.json"
        book = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        stats = [s["id"] + " -> " + ",".join(s.get("readBy") or []) for s in book.get("stats") or []]
        print(f"- {names.get(deck, deck)}: generic stats {stats}; choices {sorted(book.get('choices') or {})}")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--pair", action="append", required=True, help="deckA:deckB")
    r = sub.add_parser("run")
    r.add_argument("--cache", type=Path, required=True)
    r.add_argument("--engine-url", default="http://127.0.0.1:8792")
    r.add_argument("--matchup", action="append", required=True, help="deckA:deckB")
    r.add_argument("--matches", type=int, default=10)
    r.add_argument("--mode", choices=("playbook", "control"), default="playbook")
    r.add_argument("--seed", type=int, default=20261212)
    r.add_argument("--parallel", type=int, default=2)
    r.add_argument("--timeout", type=float, default=600)
    r.add_argument("--max-turns", type=int, default=MAX_TURNS)
    r.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("report")
    s.add_argument("results", nargs="+")
    s.add_argument("--cache", type=Path, required=True)
    s.add_argument("--json")
    m = sub.add_parser("matches")
    m.add_argument("results", nargs="+")
    m.add_argument("--cache", type=Path, required=True)
    arguments = parser.parse_args()
    {"prepare": prepare, "run": run, "report": report, "matches": per_match}[arguments.command](arguments)


if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    main()
