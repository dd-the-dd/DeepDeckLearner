"""Match context for spectators: decklists, top cards, plans and answers of the decks at a table.

The spectator views (live viewer and replays) ask for it with the deck version ids they know; the
host maps each deck to its seat's Engine player id. The per-deck part comes from the downloaded deck
snapshot (decklists, always) and, for two decks, from the matchup report (`matchup_lines_report`, deck
A on the play): card values and ranks, the top three cards, the plans and the answers.

The report can take a while (both line searches and their Monte Carlo), so it never blocks a viewer:
the first request starts it on one background worker and answers `pending` with the decklists; later
requests answer `ready` from memory, or `unavailable` (with the decklists) when it failed. A failure is
retried after `RETRY_SECONDS`.

The workers are daemon threads, never a `ThreadPoolExecutor`: Python joins an executor's threads at
exit, so a report still computing (tens of seconds) held the closing Player open. `close()` (the app's
shutdown) drops the queued reports and keeps a running one from writing its cache; a report cut off by
the exit writes nothing, or only its `.pending` file (the cache is replaced atomically), and is simply
computed again at the next start.

The favourite comes from real recorded games between the two decks when there are at least
`MIN_GAMES` (`source: 'results'`), otherwise from the analysis (`source: 'estimate'`, bounded, and left
out when a deck has no real plan).

Three or four decks: every pair of seats gets the same two-deck report (cached, so a pair already
analysed for a duel costs nothing). Each deck's ranks, tones and top three come from its average score
over its opponents, its plans from its first report (a line's kill curve is unopposed, so it does not
depend on the opponent), and its answers are the union of what it cuts at the table (against the
field). The context is `pending` while a pair is still computing, with what is ready filled in. No
favourite: the pairwise estimate does not apply to a multiplayer game.

Top cards never include a land that does nothing but tap for mana (basic lands, dual lands): they count,
but they are not what a spectator should watch.
"""

from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.lethal import EARLY_TURNS
from deepdeck_examples.effect_graph.matchup_report import score

from .blank_cards import deck_colors
from .jobs import JobValidationError
from .statistics_store import iter_rows

MAX_DECKS = 4
CACHE_SIZE = 16
RETRY_SECONDS = 60.0
TOP_CARDS = 3
PLANS = 4
STAGES = {
    "winners": "Winners bracket", "losers": "Losers bracket", "final": "Grand final",
    "round_robin": "Round robin", "swiss": "Swiss", "loss_limit": "Survival rounds",
    "groups": "Group stage", "season": "Season",
}
DECK_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")

MIN_GAMES = 20
"""Recorded games between the two decks from which their results, not the estimate, give the favourite."""
RESULTS_SECONDS = 60.0
ESTIMATE_RANGE = (0.15, 0.85)
"""The estimate is never shown beyond these odds: it rests on independent lethal curves."""
MIN_KILL = 0.10
"""A deck whose opposed lethal curve stays under this by the horizon has no real plan in the analysis
(e.g. a combo deck whose kill line it does not model): no estimate then."""
CACHE_SCHEMA = "match-context/v1"
Digest = Callable[[dict[str, Any]], str]
"""`matchup_digest` bound to the manager and Engine URL: payload -> compiled rules and code version."""
Report = Callable[[dict[str, Any]], dict[str, Any]]
"""`matchup_lines_report` bound to the manager and Engine URL: payload -> report."""


class _Workers:
    """Daemon worker threads fed by a queue: unlike a `ThreadPoolExecutor`, the interpreter does
    not wait for them at exit. Started on the first task; `close()` drops the tasks not started."""

    def __init__(self, workers: int, name: str) -> None:
        self._count = workers
        self._name = name
        self._tasks: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._closed = False

    def submit(self, task: Callable[[], None]) -> None:
        with self._lock:
            if self._closed:
                return
            if len(self._threads) < self._count:
                thread = threading.Thread(
                    target=self._run, name=f"{self._name}_{len(self._threads)}", daemon=True
                )
                self._threads.append(thread)
                thread.start()
        self._tasks.put(task)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            threads = len(self._threads)
        for _ in range(threads):
            self._tasks.put(None)

    def _run(self) -> None:
        while True:
            task = self._tasks.get()
            if task is None or self._closed:
                return
            task()


class MatchContexts:
    """Background computation of the matchup part, remembered in memory and on disk, by deck pair and format.

    `digest(payload)`: what the report depends on besides the deck ids (`matchup_digest`: compiled rules and
    code version). With it, a computed report is also written to `.deepdeck/cache/match-context/`, so a
    restarted Learner answers from disk after recompiling the decks (rule cache) instead of re-running the
    analysis.
    """

    def __init__(self, root: Path, report: Report, *, digest: Digest | None = None, workers: int = 1) -> None:
        self.root = root
        self.report = report
        self.digest = digest
        self._lock = threading.Lock()
        self._done: OrderedDict[tuple[str, ...], tuple[str, Any, float]] = OrderedDict()
        self._running: set[tuple[str, ...]] = set()
        self._results: dict[tuple[str, str], tuple[dict[str, Any] | None, float]] = {}
        self._closed = False
        self._pool = _Workers(workers, "match-context")
        # Multiplayer tables queue up to six pair reports: their own worker, so a duel never waits behind them.
        self._field_pool = _Workers(workers, "match-context-field")

    def close(self) -> None:
        """The app is shutting down: start no report, drop the queued ones, and let a running one
        finish (or be cut off by the exit) without writing its cache."""
        with self._lock:
            self._closed = True
        self._pool.close()
        self._field_pool.close()

    def get(self, deck_ids: Sequence[str], game_format: str | None = None,
            event: dict[str, Any] | None = None) -> dict[str, Any]:
        """`deck_ids` in seat order; `game_format` defaults to the first deck's."""
        ids = [deck_id.strip() for deck_id in deck_ids if deck_id.strip()]
        if not 1 <= len(ids) <= MAX_DECKS or not all(DECK_ID.fullmatch(i) for i in ids):
            raise JobValidationError(f"Give one to {MAX_DECKS} deck version ids.")
        decks: dict[str, dict[str, Any]] = {}
        plain: dict[str, set[str]] = {}
        for deck_id in dict.fromkeys(ids):
            snapshot = _snapshot(self.root, deck_id)
            if snapshot is None:
                return {"status": "unavailable", "decks": {}, "favourite": None, "event": event,
                        "reason": "A deck of this match is not downloaded on this computer."}
            game_format = game_format or str(snapshot.get("format") or "legacy")
            snapshot = {**snapshot, "colors": deck_colors(self.root, snapshot)}
            decks[deck_id] = decklist(snapshot, deck_id, _images(self.root, deck_id))
            plain[deck_id] = plain_lands(snapshot)
        game_format = (game_format or "legacy").casefold()
        if len(set(ids)) > 2:
            return self._field(ids, decks, plain, game_format, event)
        if len(ids) != 2:
            return {"status": "ready", "decks": decks, "favourite": None, "event": event}
        played = self._played(ids[0], ids[1])
        key = (ids[0], ids[1], game_format)
        state, value = self._state(key)
        if state == "ready":
            completed = with_report(decks, ids, value, plain=plain)
            return {"status": "ready", "decks": completed["decks"], "favourite": played or completed["favourite"],
                    "event": event}
        if state == "unavailable":
            return {"status": "unavailable", "decks": decks, "favourite": played, "event": event,
                    "reason": str(value)}
        return {"status": "pending", "decks": decks, "favourite": played, "event": event}

    def _field(self, ids: Sequence[str], decks: Mapping[str, dict[str, Any]], plain: Mapping[str, set[str]],
               game_format: str, event: dict[str, Any] | None) -> dict[str, Any]:
        """Three or four decks: every pair of distinct decks in seat order, filled in as their reports arrive."""
        seats = list(dict.fromkeys(ids))
        pairs = [(a, b) for i, a in enumerate(seats) for b in seats[i + 1:]]
        reports: list[tuple[str, str, Mapping[str, Any]]] = []
        pending = failed = 0
        reason = ""
        for a, b in pairs:
            state, value = self._state((a, b, game_format), field=True)
            if state == "ready":
                reports.append((a, b, value))
            elif state == "unavailable":
                failed += 1
                reason = str(value)
            else:
                pending += 1
        filled = with_field(decks, reports, plain=plain)
        if pending:
            return {"status": "pending", "decks": filled, "favourite": None, "event": event}
        if failed == len(pairs):
            return {"status": "unavailable", "decks": filled, "favourite": None, "event": event, "reason": reason}
        return {"status": "ready", "decks": filled, "favourite": None, "event": event}

    def _played(self, deck_a: str, deck_b: str) -> dict[str, Any] | None:
        """The favourite from real games between the two decks, re-read at most every `RESULTS_SECONDS`."""
        pair = (deck_a, deck_b)
        with self._lock:
            found = self._results.get(pair)
            if found is not None and time.monotonic() - found[1] < RESULTS_SECONDS:
                return found[0]
        value = results_favourite(head_to_head(self.root, deck_a, deck_b))
        with self._lock:
            self._results[pair] = (value, time.monotonic())
        return value

    def _state(self, key: tuple[str, ...], *, field: bool = False) -> tuple[str, Any]:
        with self._lock:
            found = self._done.get(key)
            if found is not None:
                state, value, at = found
                if state == "ready" or time.monotonic() - at < RETRY_SECONDS:
                    self._done.move_to_end(key)
                    return state, value
                del self._done[key]
            if key not in self._running and not self._closed:
                self._running.add(key)
                (self._field_pool if field else self._pool).submit(lambda: self._compute(key))
        return "pending", None

    def _compute(self, key: tuple[str, ...]) -> None:
        deck_a, deck_b, game_format = key
        payload = {"deckA": deck_a, "deckB": deck_b, "format": game_format, "onThePlay": True}
        try:
            path = self._path(key, self.digest(payload)) if self.digest else None
            value: Any = _read_cache(path) if path else None
            if value is None:
                value = slim(self.report(payload))
                if path and not self._closed:
                    _write_cache(path, value)
            state = "ready"
        except JobValidationError as error:
            state, value = "unavailable", str(error)
        except Exception as error:  # noqa: BLE001 - a broken analysis must only hide the panels
            state, value = "unavailable", f"The matchup analysis failed: {error}"
        with self._lock:
            self._running.discard(key)
            self._done[key] = (state, value, time.monotonic())
            self._done.move_to_end(key)
            while len(self._done) > CACHE_SIZE:
                self._done.popitem(last=False)

    def _path(self, key: tuple[str, ...], digest: str) -> Path:
        name = hashlib.sha256(json.dumps([*key, digest, CACHE_SCHEMA]).encode("utf-8")).hexdigest()[:32]
        return self.root / ".deepdeck" / "cache" / "match-context" / f"{name}.json"


def slim(report: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a matchup report the context reads (the full report also holds curves per card)."""
    verdict = report.get("verdict") or {}
    rows = ("card", "tone", "dropEarly", "cutValue", "cutEarly", "turnShift", "cuts", "reason")
    plan_fields = ("id", "rank", "label", "kind", "typicalTurn", "cards", "lethal")
    return {
        "samples": report.get("samples"),
        "verdict": {side: {"lethalCurve": (verdict.get(side) or {}).get("lethalCurve") or [],
                           "deploy": {"curve": ((verdict.get(side) or {}).get("deploy") or {}).get("curve") or []}}
                    for side in ("me", "opponent")},
        "plans": {side: [{k: ({"curve": (p.get("lethal") or {}).get("curve") or []} if k == "lethal" else p.get(k))
                          for k in plan_fields} for p in (report.get("plans") or {}).get(side) or []]
                  for side in ("me", "opponent")},
        "cards": {side: [{k: row.get(k) for k in rows} for row in (report.get("cards") or {}).get(side) or []]
                  for side in ("me", "opponent")},
        "cuts": [{k: cut.get(k) for k in ("side", "card", "line", "text")} for cut in report.get("cuts") or []],
    }


def _read_cache(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write_cache(path: Path, value: Mapping[str, Any]) -> None:
    """Best effort: a full disk only costs the next restart a recomputation."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".pending")
        pending.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
        pending.replace(path)
    except OSError:
        pass


# -- real results ------------------------------------------------------------------------------------


def head_to_head(root: Path, deck_a: str, deck_b: str) -> dict[str, int]:
    """Games the Learner recorded between exactly these two deck versions: wins per deck and draws.

    Sources: the statistics store (`.deepdeck/statistics/matches`: every local batch and competition game,
    one file per game) and the older per-agent `local-results.jsonl` files, merged by match id. A mirror
    counts nothing (it cannot favour one deck).
    """
    counts = {deck_a: 0, deck_b: 0, "draws": 0, "games": 0}
    if deck_a == deck_b:
        return counts
    games: dict[str, dict[str, dict[str, Any]]] = {}
    for row in iter_rows(root):
        match = str(row.get("replayId") or f"{row.get('batchId')}:{row.get('gameIndex')}")
        games.setdefault(match, {})[str(row.get("playerId") or row.get("actorId"))] = row
    for path in (*root.glob(".deepdeck/agents/*/local-results.jsonl"), *root.glob(".deepdeck/players/*/local-results.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not (row.get("replayId") or row.get("batchId")):
                continue
            match = str(row.get("replayId") or f"{row.get('batchId')}:{row.get('gameIndex')}")
            games.setdefault(match, {}).setdefault(str(row.get("playerId") or path.parent.name), row)
    for rows in games.values():
        decks = [str(row.get("deckVersionId")) for row in rows.values()]
        if len(decks) != 2 or set(decks) != {deck_a, deck_b}:
            continue
        results = {str(row.get("deckVersionId")): row.get("result") for row in rows.values()}
        if not all(r in {"win", "loss", "draw"} for r in results.values()):
            continue
        counts["games"] += 1
        winner = next((deck for deck, result in results.items() if result == "win"), None)
        if winner is None:
            counts["draws"] += 1
        else:
            counts[winner] += 1
    return counts


def results_favourite(counts: Mapping[str, int]) -> dict[str, Any] | None:
    """The deck with more wins over at least `MIN_GAMES` recorded games (draws count as games)."""
    games = int(counts.get("games", 0))
    decks = [key for key in counts if key not in {"games", "draws"}]
    if games < MIN_GAMES or len(decks) != 2:
        return None
    deck = max(decks, key=lambda d: (counts[d], d == decks[0]))
    return {"deckVersionId": deck, "winRate": round(counts[deck] / games, 4), "samples": games, "source": "results"}


# -- decklists ---------------------------------------------------------------------------------------


def _snapshot(root: Path, deck_id: str) -> dict[str, Any] | None:
    try:
        value = json.loads((root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _images(root: Path, deck_id: str) -> dict[str, str]:
    from .matchup_analysis import card_images

    return card_images(root, deck_id)


def decklist(snapshot: Mapping[str, Any], deck_id: str, images: Mapping[str, str]) -> dict[str, Any]:
    """Name, colors, archetype and the main deck and sideboard of a downloaded snapshot, counts by name."""
    sections: dict[str, dict[str, dict[str, Any]]] = {"main": {}, "sideboard": {}}
    for entry in snapshot.get("cards") or []:
        if not isinstance(entry, dict) or not str(entry.get("name") or "").strip():
            continue
        section = entry.get("section") or "main"
        target = "sideboard" if section in {"sideboard", "companion"} else "main" if section in {"main", "commander"} else None
        if target is None:
            continue
        name = str(entry["name"]).strip()
        try:
            count = max(0, int(entry.get("quantity", 1)))
        except (TypeError, ValueError):
            count = 0
        if not count:
            continue
        row = sections[target].setdefault(name, {"name": name, "count": 0, "imageUrl": images.get(name) or str(entry.get("imageUri") or entry.get("imageUrl") or "")})
        row["count"] += count
    colors = [str(c) for c in snapshot.get("colors") or [] if isinstance(c, str)]
    archetype = snapshot.get("archetype")
    return {
        "deckVersionId": deck_id,
        "deckName": str(snapshot.get("name") or "Deck"),
        "archetype": str(archetype) if isinstance(archetype, str) and archetype.strip() else None,
        "colors": colors,
        "main": [{**row, "tone": None, "rank": None} for row in sections["main"].values()],
        "sideboard": list(sections["sideboard"].values()),
        "top": [], "plans": [], "answers": [],
    }


# -- the matchup part ----------------------------------------------------------------------------------


def plain_lands(snapshot: Mapping[str, Any]) -> set[str]:
    """The deck's lands that only tap for mana (basics, duals): never a top card.

    Reminder text is ignored, and so are "enters tapped" lines; a land with any other ability (Wasteland,
    a fetch land, a surveil land) is kept.
    """
    out: set[str] = set()
    for entry in snapshot.get("cards") or []:
        if not isinstance(entry, dict):
            continue
        type_line = str(entry.get("typeLine") or "")
        name = str(entry.get("name") or "").strip()
        if not name or "Land" not in type_line.split("//")[0]:
            continue
        if "Basic" in type_line:
            out.add(name)
            continue
        text = _REMINDER.sub("", str(entry.get("oracleText") or ""))
        rest = [line.strip() for line in text.splitlines() if line.strip()]
        if all(_MANA_ONLY.fullmatch(line) for line in rest):
            out.add(name)
    return out


_REMINDER = re.compile(r"\([^)]*\)")
_MANA_ONLY = re.compile(r"(\{T\}: Add [^.]*\.|This land enters tapped\.|.* enters (the battlefield )?tapped\.)",
                        re.IGNORECASE)


def _fill(deck: dict[str, Any], scored: Sequence[tuple[Mapping[str, Any], float, str]],
          plan_rows: Sequence[Mapping[str, Any]], plain: set[str]) -> None:
    """Ranks, tones, top three and plans of one deck.

    `scored`: one entry per card, best first: (the report row that explains it, its score, its reason).
    """
    ranks = {str(row["card"]): (index, row) for index, (row, _, _) in enumerate(scored, start=1)}
    images = {card["name"]: card["imageUrl"] for card in deck["main"]}
    deck["main"] = [{**card, "tone": ranks[card["name"]][1].get("tone") if card["name"] in ranks else None,
                     "rank": ranks[card["name"]][0] if card["name"] in ranks else None} for card in deck["main"]]
    deck["main"].sort(key=lambda card: (card["rank"] is None, card["rank"] or 0, card["name"]))
    deck["top"] = [{"name": str(row["card"]), "imageUrl": images.get(str(row["card"]), ""), "reason": reason}
                   for row, value, reason in scored if value > 0 and str(row["card"]) not in plain][:TOP_CARDS]
    deck["plans"] = plans(plan_rows)


def _side_view(report: Mapping[str, Any], side: str, their_name: str) -> list[tuple[Mapping[str, Any], float, str]]:
    other = "opponent" if side == "me" else "me"
    rows = list((report.get("cards") or {}).get(side) or [])
    their_plans = {p["id"]: p for p in (report.get("plans") or {}).get(other) or []}
    deploy = (((report.get("verdict") or {}).get(side) or {}).get("deploy") or {}).get("curve") or []
    return [(row, score(row), top_reason(row, deploy, their_plans, their_name)) for row in rows]


def with_report(decks: Mapping[str, dict[str, Any]], ids: Sequence[str], report: Mapping[str, Any],
                plain: Mapping[str, set[str]] | None = None) -> dict[str, Any]:
    """The decklists completed from the report of `ids[0]` (me, on the play) against `ids[1]` (opponent).

    A mirror (the same deck twice) keeps one entry: the `me` side.
    """
    sides = {"me": ids[0], "opponent": ids[1]}
    out = {deck_id: dict(deck) for deck_id, deck in decks.items()}
    for side in ("opponent", "me"):  # `me` last: it wins a mirror
        other = "opponent" if side == "me" else "me"
        deck = out[sides[side]]
        # The report's own order (its ranking), not re-sorted by score.
        _fill(deck, _side_view(report, side, decks[sides[other]]["deckName"]),
              (report.get("plans") or {}).get(side) or [], (plain or {}).get(sides[side], set()))
        deck["answers"] = answers(report.get("cuts") or [], side)
    return {"decks": out, "favourite": favourite(report, sides)}


def with_field(decks: Mapping[str, dict[str, Any]], reports: Sequence[tuple[str, str, Mapping[str, Any]]],
               plain: Mapping[str, set[str]] | None = None) -> dict[str, dict[str, Any]]:
    """Three or four decks, from the pair reports that are ready: `(deck on the play, opponent, report)`."""
    out = {deck_id: dict(deck) for deck_id, deck in decks.items()}
    for deck_id, deck in out.items():
        views: list[list[tuple[Mapping[str, Any], float, str]]] = []
        plan_rows: Sequence[Mapping[str, Any]] | None = None
        found: list[Mapping[str, Any]] = []
        for a, b, report in reports:
            if deck_id not in (a, b):
                continue
            side, opponent = ("me", b) if deck_id == a else ("opponent", a)
            views.append(_side_view(report, side, decks[opponent]["deckName"]))
            if plan_rows is None:
                plan_rows = (report.get("plans") or {}).get(side) or []
            found.extend(answers(report.get("cuts") or [], side))
        if not views:
            continue
        # The average score over the opponents analysed; the reason from the pairing where it matters most.
        total: dict[str, list[float]] = {}
        best: dict[str, tuple[Mapping[str, Any], float, str]] = {}
        for view in views:
            for row, value, reason in view:
                card = str(row["card"])
                total.setdefault(card, []).append(value)
                if card not in best or value > best[card][1]:
                    best[card] = (row, value, reason)
        mean = {card: sum(values) / len(views) for card, values in total.items()}
        scored = sorted(((best[card][0], mean[card], best[card][2]) for card in total),
                        key=lambda entry: (-entry[1], str(entry[0]["card"])))
        _fill(deck, scored, plan_rows or [], (plain or {}).get(deck_id, set()))
        deck["answers"] = _merge_answers(found)
    return out


def _merge_answers(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One answer per card across the table's opponents."""
    merged: dict[str, dict[str, Any]] = {}
    for entry in entries:
        card = str(entry["card"])
        if card not in merged:
            merged[card] = {"card": card, "cuts": list(entry["cuts"]), "text": entry["text"]}
            continue
        target = merged[card]
        target["cuts"] += [line for line in entry["cuts"] if line not in target["cuts"]]
        if entry["text"] and entry["text"] not in target["text"]:
            target["text"] = "; ".join(part for part in (target["text"], entry["text"]) if part)
    return list(merged.values())


def _pts(p: float) -> int:
    return max(1, round(p * 100))


def top_reason(row: Mapping[str, Any], deploy: Sequence[float], their_plans: Mapping[str, Mapping[str, Any]],
               their_name: str) -> str:
    """One short sentence from the component of `score(row)` that dominates."""
    drops = list(row.get("dropEarly") or [])
    carried = max(drops, default=0.0)
    cut = max(float(row.get("cutValue") or 0.0), max(row.get("cutEarly") or [0.0]))
    if cut > carried and row.get("cuts"):
        plan = min((their_plans[c] for c in row["cuts"] if c in their_plans),
                   key=lambda p: p.get("rank", 99), default=None)
        target = f"{possessive(their_name)} {_plan_name(plan)}" if plan else f"{possessive(their_name)} plan"
        return f"Cuts {target} ({_pts(cut)} pts of their wins)"
    if carried > 0 and drops:
        turn = EARLY_TURNS[drops.index(carried)]
        base = deploy[turn - 1] if len(deploy) >= turn else 0.0
        if base > 0:
            return f"Carries {min(1.0, carried / base):.0%} of the plan online by turn {turn}"
        return f"Without it, the plan is online by turn {turn} {_pts(carried)} pts less often"
    if cut > 0:
        return f"Takes {_pts(cut)} pts off {possessive(their_name)} wins"
    shift = float(row.get("turnShift") or 0.0)
    if shift > 0:
        return f"Brings the kill {shift:g} turn{'s' if shift != 1 else ''} earlier"
    first = str(row.get("reason") or "").split(";")[0].strip()
    return first[:1].upper() + first[1:] if first else "Key card in this matchup"


def possessive(name: str) -> str:
    """English possessive of a deck name: "Reanimator's", but "Boros Humains'"."""
    return f"{name}'" if name.endswith(("s", "S")) else f"{name}'s"


def _plan_name(plan: Mapping[str, Any]) -> str:
    """A short name for a sentence: line labels list every piece and can be very long."""
    label = str(plan.get("label") or "")
    if plan.get("rank") == 1:
        return "main line"
    return label if 0 < len(label) <= 32 else f"line #{plan.get('rank', '?')}"


def plans(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The deck's plans, with `share` = the part of the deck's wins each line carries alone.

    Each line's lethal curve is "this line alone has killed by the horizon, unopposed"; lines overlap, so
    the shares are the lines' kill chances normalised to one (a lock or an engine line, which kills
    nothing by itself, has share 0).
    """
    kills = [float(((row.get("lethal") or {}).get("curve") or [0.0])[-1]) for row in rows]
    total = sum(kills)
    out: list[dict[str, Any]] = [{
        "id": str(row["id"]), "label": str(row.get("label") or row["id"]), "kind": str(row.get("kind") or "line"),
        "typicalTurn": row.get("typicalTurn"), "share": round(kill / total, 4) if total > 0 else 0.0,
        "pieces": list(row.get("cards") or []),
    } for row, kill in zip(rows, kills, strict=True)]
    out.sort(key=lambda p: (-float(p["share"]), str(p["id"])))
    return [p for p in out if p["share"] > 0 or p["kind"] == "lock"][:PLANS]


def answers(cuts: Sequence[Mapping[str, Any]], side: str) -> list[dict[str, Any]]:
    """This side's cards that cut the other side's lines, one entry per card."""
    found: dict[str, dict[str, Any]] = {}
    for cut in cuts:
        if cut.get("side") != side:
            continue
        entry = found.setdefault(str(cut["card"]), {"card": str(cut["card"]), "cuts": [], "texts": []})
        if cut["line"] not in entry["cuts"]:
            entry["cuts"].append(cut["line"])
        text = str(cut.get("text") or "")
        if text and text not in entry["texts"]:
            entry["texts"].append(text)
    out = []
    for entry in found.values():
        text = "; ".join(entry["texts"][:2])
        out.append({"card": entry["card"], "cuts": entry["cuts"], "text": text[:1].upper() + text[1:]})
    return out


def favourite(report: Mapping[str, Any], sides: Mapping[str, str]) -> dict[str, Any] | None:
    """The deck more likely to kill first, from both sides' opposed lethal curves (an estimate).

    The curves are P(this deck has killed by its turn T) against the other deck's defense. Taken as
    independent, a deck wins when it kills before the other one has; the two play orders are averaged,
    and games where nobody kills by the horizon are left out. `samples`: the report's library orders.

    Left out when a deck has no real plan (its curve stays under `MIN_KILL`); kept within `ESTIMATE_RANGE`.
    """
    verdict = report.get("verdict") or {}
    a = list((verdict.get("me") or {}).get("lethalCurve") or [])
    b = list((verdict.get("opponent") or {}).get("lethalCurve") or [])
    if not a or not b or a[-1] < MIN_KILL or b[-1] < MIN_KILL:
        return None
    wins_a = (_first(a, b) + (1 - _first(b, a) - _nobody(a, b))) / 2
    decided = 1 - _nobody(a, b)
    if decided <= 0:
        return None
    low, high = ESTIMATE_RANGE
    rate_a = min(high, max(low, wins_a / decided))
    deck, rate = (sides["me"], rate_a) if rate_a >= 0.5 else (sides["opponent"], 1 - rate_a)
    return {"deckVersionId": deck, "winRate": round(rate, 4), "samples": int(report.get("samples") or 0),
            "source": "estimate"}


def _first(x: Sequence[float], y: Sequence[float]) -> float:
    """P(x kills before y), x taking each turn first."""
    total, previous = 0.0, 0.0
    for t in range(min(len(x), len(y))):
        killed_now = max(0.0, x[t] - previous)
        y_before = y[t - 1] if t > 0 else 0.0
        total += killed_now * (1 - y_before)
        previous = x[t]
    return total


def _nobody(x: Sequence[float], y: Sequence[float]) -> float:
    n = min(len(x), len(y))
    return (1 - x[n - 1]) * (1 - y[n - 1]) if n else 1.0


# -- the event -----------------------------------------------------------------------------------------


def competition_event(competition: Mapping[str, Any], match_id: str) -> dict[str, Any] | None:
    """Label, stage and score of a competition match; its seats' pilots, records and current ranks."""
    match = next((m for m in competition.get("matches") or [] if m.get("id") == match_id), None)
    if match is None:
        return None
    stage = STAGES.get(str(match.get("stage")), str(match.get("stage") or "")) or None
    if stage and match.get("stage") not in {"final"} and match.get("round"):
        stage = f"{stage} · round {match['round']}"
    wins = match.get("seriesWins") or (match.get("score") if match.get("status") == "done" else None)
    score_text = "-".join(str(int(w)) for w in wins) if isinstance(wins, list) and wins else None
    entrants = {e["id"]: e for e in competition.get("entrants") or [] if isinstance(e, dict) and e.get("id")}
    table = {row["id"]: row for row in competition.get("standings") or [] if isinstance(row, dict) and row.get("id")}
    seats = []
    for player in match.get("players") or []:
        entrant = entrants.get(player) or {}
        row = table.get(player)
        seats.append({
            "deckVersionId": entrant.get("deck_id"),
            "pilot": {"label": str(entrant.get("agentName") or entrant.get("name") or "Pilot"),
                      "kind": "human" if entrant.get("kind") == "human" else "ai"} if entrant else None,
            "record": {key: int(row.get(key, 0)) for key in ("wins", "losses", "draws")} if row else None,
            "rank": int(row["rank"]) if row and row.get("rank") else None,
        })
    return {"label": str(competition.get("name") or "Competition"), "stage": stage, "score": score_text,
            "seats": seats}
