"""Match context for spectators: decklists, top cards, plans and answers of the decks at a table.

The spectator views (live viewer and replays) ask for it with the deck version ids they know; the
host maps each deck to its seat's Engine player id. The per-deck part comes from the downloaded deck
snapshot (decklists, always) and, for two decks, from the matchup report (`matchup_lines_report`, deck
A on the play): card values and ranks, the top three cards, the plans and the answers.

The report can take a while (both line searches and their Monte Carlo), so it never blocks a viewer:
the first request starts it on one background worker and answers `pending` with the decklists; later
requests answer `ready` from memory, or `unavailable` (with the decklists) when it failed. A failure is
retried after `RETRY_SECONDS`.

Three or four decks: the pairwise analysis does not apply, so the context is `ready` with decklists
only (no tones, ranks, top cards, plans or answers) and no favourite.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.lethal import EARLY_TURNS
from deepdeck_examples.effect_graph.matchup_report import score

from .jobs import JobValidationError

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

Report = Callable[[dict[str, Any]], dict[str, Any]]
"""`matchup_lines_report` bound to the manager and Engine URL: payload -> report."""


class MatchContexts:
    """Background computation and memory of the matchup part, by deck pair and format."""

    def __init__(self, root: Path, report: Report, *, workers: int = 1) -> None:
        self.root = root
        self.report = report
        self._lock = threading.Lock()
        self._done: OrderedDict[tuple[str, ...], tuple[str, Any, float]] = OrderedDict()
        self._running: set[tuple[str, ...]] = set()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="match-context")

    def get(self, deck_ids: Sequence[str], game_format: str | None = None,
            event: dict[str, Any] | None = None) -> dict[str, Any]:
        """`deck_ids` in seat order; `game_format` defaults to the first deck's."""
        ids = [deck_id.strip() for deck_id in deck_ids if deck_id.strip()]
        if not 1 <= len(ids) <= MAX_DECKS or not all(DECK_ID.fullmatch(i) for i in ids):
            raise JobValidationError(f"Give one to {MAX_DECKS} deck version ids.")
        decks: dict[str, dict[str, Any]] = {}
        for deck_id in dict.fromkeys(ids):
            snapshot = _snapshot(self.root, deck_id)
            if snapshot is None:
                return {"status": "unavailable", "decks": {}, "favourite": None, "event": event,
                        "reason": "A deck of this match is not downloaded on this computer."}
            game_format = game_format or str(snapshot.get("format") or "legacy")
            decks[deck_id] = decklist(snapshot, deck_id, _images(self.root, deck_id))
        game_format = (game_format or "legacy").casefold()
        if len(ids) != 2:
            return {"status": "ready", "decks": decks, "favourite": None, "event": event}
        key = (ids[0], ids[1], game_format)
        state, value = self._state(key)
        if state == "ready":
            return {"status": "ready", **with_report(decks, ids, value), "event": event}
        if state == "unavailable":
            return {"status": "unavailable", "decks": decks, "favourite": None, "event": event,
                    "reason": str(value)}
        return {"status": "pending", "decks": decks, "favourite": None, "event": event}

    def _state(self, key: tuple[str, ...]) -> tuple[str, Any]:
        with self._lock:
            found = self._done.get(key)
            if found is not None:
                state, value, at = found
                if state == "ready" or time.monotonic() - at < RETRY_SECONDS:
                    self._done.move_to_end(key)
                    return state, value
                del self._done[key]
            if key not in self._running:
                self._running.add(key)
                self._pool.submit(self._compute, key)
        return "pending", None

    def _compute(self, key: tuple[str, ...]) -> None:
        deck_a, deck_b, game_format = key
        try:
            value: Any = self.report({"deckA": deck_a, "deckB": deck_b, "format": game_format, "onThePlay": True})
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


def with_report(decks: Mapping[str, dict[str, Any]], ids: Sequence[str], report: Mapping[str, Any]) -> dict[str, Any]:
    """The decklists completed from the report of `ids[0]` (me, on the play) against `ids[1]` (opponent).

    A mirror (the same deck twice) keeps one entry: the `me` side.
    """
    sides = {"me": ids[0], "opponent": ids[1]}
    out = {deck_id: dict(deck) for deck_id, deck in decks.items()}
    for side in ("opponent", "me"):  # `me` last: it wins a mirror
        other = "opponent" if side == "me" else "me"
        deck = out[sides[side]]
        rows = list((report.get("cards") or {}).get(side) or [])
        their_plans = {p["id"]: p for p in (report.get("plans") or {}).get(other) or []}
        their_name = decks[sides[other]]["deckName"]
        deploy = (((report.get("verdict") or {}).get(side) or {}).get("deploy") or {}).get("curve") or []
        ranks = {row["card"]: (index, row) for index, row in enumerate(rows, start=1)}
        images = {card["name"]: card["imageUrl"] for card in deck["main"]}
        deck["main"] = [{**card, "tone": ranks[card["name"]][1].get("tone") if card["name"] in ranks else None,
                         "rank": ranks[card["name"]][0] if card["name"] in ranks else None} for card in deck["main"]]
        deck["main"].sort(key=lambda card: (card["rank"] is None, card["rank"] or 0, card["name"]))
        deck["top"] = [{"name": row["card"], "imageUrl": images.get(row["card"], ""),
                        "reason": top_reason(row, deploy, their_plans, their_name)}
                       for row in rows if score(row) > 0][:TOP_CARDS]
        deck["plans"] = plans((report.get("plans") or {}).get(side) or [])
        deck["answers"] = answers(report.get("cuts") or [], side)
    return {"decks": out, "favourite": favourite(report, sides)}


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
        target = f"{their_name}'s {_plan_name(plan)}" if plan else f"{their_name}'s plan"
        return f"Cuts {target} ({_pts(cut)} pts of their wins)"
    if carried > 0 and drops:
        turn = EARLY_TURNS[drops.index(carried)]
        base = deploy[turn - 1] if len(deploy) >= turn else 0.0
        if base > 0:
            return f"Carries {min(1.0, carried / base):.0%} of the plan online by turn {turn}"
        return f"Without it, the plan is online by turn {turn} {_pts(carried)} pts less often"
    if cut > 0:
        return f"Takes {_pts(cut)} pts off {their_name}'s wins"
    shift = float(row.get("turnShift") or 0.0)
    if shift > 0:
        return f"Brings the kill {shift:g} turn{'s' if shift != 1 else ''} earlier"
    first = str(row.get("reason") or "").split(";")[0].strip()
    return first[:1].upper() + first[1:] if first else "Key card in this matchup"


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
    """
    verdict = report.get("verdict") or {}
    a = list((verdict.get("me") or {}).get("lethalCurve") or [])
    b = list((verdict.get("opponent") or {}).get("lethalCurve") or [])
    if not a or not b:
        return None
    wins_a = (_first(a, b) + (1 - _first(b, a) - _nobody(a, b))) / 2
    decided = 1 - _nobody(a, b)
    if decided <= 0:
        return None
    rate_a = min(1.0, max(0.0, wins_a / decided))
    deck, rate = (sides["me"], rate_a) if rate_a >= 0.5 else (sides["opponent"], 1 - rate_a)
    return {"deckVersionId": deck, "winRate": round(rate, 4), "samples": int(report.get("samples") or 0)}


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
    """Label, stage and score of a competition match, and its seats' pilots and records in seat order."""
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
            "record": {"wins": int(row.get("wins", 0)), "losses": int(row.get("losses", 0))} if row else None,
        })
    return {"label": str(competition.get("name") or "Competition"), "stage": stage, "score": score_text,
            "seats": seats}
