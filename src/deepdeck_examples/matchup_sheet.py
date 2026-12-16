"""The matchup sheet: an explainable, numbered reading of one pair of decks, checked against the
Engine (grid step 5, `docs/science-journal.md`).

Sources, all computed without the Engine but the last:

- **Clocks**: each side's lethal curve from the effect-graph matchup report
  (`playbook.sources.matchup_reports`): P(its lines kill by its turn t), with the opponent's
  removal, counters and locks already applied, me on the play and on the draw.
- **Deck profiles** (`deck_profile`): mana resilience, the disruption each deck carries, the
  graveyard reliance.
- **The Engine**: paired bench games (`scripts/science_bench.py`), a draw counting half.

Quantities:

- **The race**: the two kill turns taken as independent draws from the two curves. I win if I
  kill first; on equal turns the side on the play kills first. Neither by the horizon is the
  **late game**, counted as a coin flip. Model score = P(I kill first) + P(late) / 2.
- **Who is the beatdown**: the side that kills first more often must press; the other plays for
  the late game, where its answers matter more.
- **Regime weights**: P(combo imminent) is the chance the combo side's best line is online by
  its turn 3 before interaction; the rest splits into **race** (someone kills by the horizon)
  and **attrition** (the late game) in the race's proportions.
- **Key cards**: each side's cards with the largest value in the report (plan carried, enemy
  plan removed), with the report's own reason.
- **Cross vulnerabilities**: for each disruption a deck carries (Wasteland, Daze, Stifle, Port,
  graveyard hate), the chance to hold one by turn 2 times what one hit costs the other deck (its
  profile's drop in P(key mana by turn K + 1), or the share of its cards that feed on the
  graveyard).
- **The gap**: model score minus Engine score, with the Engine's 95% interval (Wilson).

Named simplifications: the clocks are independent (no blocking between the two clocks, which
the combat game handles on a board, not here); the late game is a coin flip; the regime weights
use the goldfish curve of the combo line; the Engine score depends on the agents that played.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .deck_profile import DeckProfile, cards_seen

COMBO_TURN = 3
"""A combo line online by this turn makes the combo-imminent regime."""
SEEN_BY = 2
"""Disruption counts when held by this turn (on the play)."""
KEY_CARDS = 3
Z95 = 1.96


@dataclass(frozen=True)
class Race:
    win: float
    lose: float
    late: float

    @property
    def score(self) -> float:
        return self.win + self.late / 2


def kill_law(curve: Sequence[float]) -> list[float]:
    """P(the first kill on turn t), t = 1..horizon, from P(killed by turn t)."""
    out, previous = [], 0.0
    for p in curve:
        p = max(p, previous)
        out.append(p - previous)
        previous = p
    return out


def race(mine: Sequence[float], theirs: Sequence[float], *, on_play: bool) -> Race:
    """Who kills first, the two kill turns independent; equal turns go to the side on the play."""
    pm, pa = kill_law(mine), kill_law(theirs)
    horizon = min(len(pm), len(pa))
    cm, ca = sum(pm[:horizon]), sum(pa[:horizon])
    win = lose = 0.0
    for t in range(horizon):
        their_later = 1 - sum(pa[: t + 1])
        my_later = 1 - sum(pm[: t + 1])
        win += pm[t] * (their_later + (pa[t] if on_play else 0.0))
        lose += pa[t] * (my_later + (0.0 if on_play else pm[t]))
    return Race(win, lose, (1 - cm) * (1 - ca))


def wilson(score: float, n: int, z: float = Z95) -> tuple[float, float]:
    """95% interval of a proportion (a draw counted as half a win)."""
    if n == 0:
        return 0.0, 1.0
    centre = (score + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(score * (1 - score) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def at_least_one(copies: int, size: int, seen: int) -> float:
    if copies <= 0:
        return 0.0
    return 1 - math.comb(size - copies, seen) / math.comb(size, seen)


@dataclass
class Vulnerability:
    actor: str
    kind: str
    copies: int
    p_held: float
    cost: float
    """What one hit costs the victim: points of P(key mana by turn K + 1), or graveyard share."""

    @property
    def value(self) -> float:
        return self.p_held * self.cost


def cross_vulnerabilities(actor: DeckProfile, victim: DeckProfile) -> list[Vulnerability]:
    seen = cards_seen(SEEN_BY)
    size = actor.size - (1 if actor.size > 80 else 0)
    out = []
    for kind, copies in actor.disruptors.items():
        if kind == "graveyardHate":
            cost = victim.graveyard_cards / max(1, victim.size - victim.lands)
        elif kind in victim.disruption:
            cost = max(0.0, victim.one_late - victim.disruption[kind])
        else:
            continue
        out.append(Vulnerability(actor.name, kind, copies, at_least_one(copies, size, seen), cost))
    return sorted(out, key=lambda v: -v.value)


def path_kind(plans: Sequence[Mapping[str, Any]], reanimators: set[str]) -> str:
    """"combo" when the side's best line cheats a creature in or is a loop or lock; else "combat"."""
    if not plans:
        return "none"
    best = plans[0]
    if set(best.get("cards") or []) & reanimators or best.get("kind") in {"loop", "combo", "lock"}:
        return "combo"
    return "combat"


def key_cards(rows: Sequence[Mapping[str, Any]], n: int = KEY_CARDS) -> list[dict[str, Any]]:
    """The cards the report values most: plan carried early, enemy plan cut, lethal turn moved."""

    def worth(row: Mapping[str, Any]) -> float:
        early = max([0.0, *(row.get("dropEarly") or [])])
        return float(max(early, float(row.get("cutValue") or 0.0), abs(float(row.get("turnShift") or 0.0)) / 4))

    good = [r for r in rows if r.get("tone") == "good"]
    ranked = sorted(good, key=worth, reverse=True)[:n]
    return [{"card": r["card"], "value": round(worth(r), 3), "reason": r.get("reason", "")} for r in ranked]


@dataclass
class EngineRecord:
    games: int
    score: float
    play: tuple[int, float]
    draw: tuple[int, float]
    agent: str

    @property
    def interval(self) -> tuple[float, float]:
        return wilson(self.score, self.games)


def engine_record(rows: Sequence[Mapping[str, Any]], agent: str) -> EngineRecord | None:
    """Bench games of the subject (`result`: 1 win, 0.5 draw, 0 loss; `subjectStarts`)."""
    if not rows:
        return None

    def mean(sub: Sequence[Mapping[str, Any]]) -> tuple[int, float]:
        return len(sub), (sum(float(r["result"]) for r in sub) / len(sub) if sub else 0.0)

    games, score = mean(rows)
    return EngineRecord(games, score, mean([r for r in rows if r.get("subjectStarts")]),
                        mean([r for r in rows if not r.get("subjectStarts")]), agent)


@dataclass
class MatchupSheet:
    me: str
    them: str
    races: dict[str, Race]
    speeds: dict[str, dict[str, int | None]]
    consistency: dict[str, dict[str, float]]
    best_lines: dict[str, str]
    paths: dict[str, str]
    regimes: dict[str, float]
    beatdown: str
    key_cards: dict[str, list[dict[str, Any]]]
    vulnerabilities: list[Vulnerability]
    engine: EngineRecord | None
    sentences: list[str] = field(default_factory=list)

    @property
    def model(self) -> float:
        return (self.races["play"].score + self.races["draw"].score) / 2

    @property
    def gap(self) -> float | None:
        return None if self.engine is None else self.model - self.engine.score

    def to_dict(self) -> dict[str, Any]:
        return {
            "me": self.me, "them": self.them, "model": round(self.model, 3),
            "races": {k: {"win": round(r.win, 3), "lose": round(r.lose, 3), "late": round(r.late, 3),
                          "score": round(r.score, 3)} for k, r in self.races.items()},
            "speeds": self.speeds, "consistency": self.consistency, "bestLines": self.best_lines,
            "paths": self.paths, "regimes": {k: round(v, 3) for k, v in self.regimes.items()},
            "beatdown": self.beatdown, "keyCards": self.key_cards,
            "vulnerabilities": [{**v.__dict__, "value": round(v.value, 3)} for v in self.vulnerabilities],
            "engine": None if self.engine is None else {
                "games": self.engine.games, "score": round(self.engine.score, 3),
                "interval": [round(x, 3) for x in self.engine.interval], "agent": self.engine.agent,
                "play": self.engine.play, "draw": self.engine.draw},
            "gap": None if self.gap is None else round(self.gap, 3),
            "sentences": self.sentences,
        }


def short_reason(card: str, reason: str, limit: int = 110) -> str:
    """The first clause of the report's reason (after the card's own name, if it leads)."""
    head, _, rest = reason.partition(":")
    text = rest if head.strip() == card and rest else head
    for stop in (";", " — "):
        text = text.split(stop)[0]
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _pct(p: float) -> str:
    return f"{round(100 * p)}%"


SCENARIO_WORDS = {"wasteland": "land destruction like Wasteland", "port": "land tapping like Rishadan Port",
                  "daze": "soft counters like Daze", "stifle": "ability counters like Stifle",
                  "graveyardHate": "graveyard hate"}


def build_sheet(me: DeckProfile, them: DeckProfile, reports: Mapping[str, Mapping[str, Any]],
                reanimators: Mapping[str, set[str]], engine: EngineRecord | None = None) -> MatchupSheet:
    """`reports`: the effect-graph matchup reports with me on the "play" and on the "draw";
    `reanimators`: per side ("me", "opponent") the names of its reanimation cards."""
    races, speeds, consistency = {}, {}, {}
    for seat, report in reports.items():
        verdict = report["verdict"]
        mine, theirs = verdict["me"]["lethalCurve"], verdict["opponent"]["lethalCurve"]
        races[seat] = race(mine, theirs, on_play=seat == "play")
        speeds[seat] = {s: verdict[s].get("speed") for s in ("me", "opponent")}
        consistency[seat] = {s: round(float(verdict[s].get("consistency") or 0.0), 3) for s in ("me", "opponent")}
    play = reports["play"]
    best = {s: ((play["verdict"][s].get("bestLine") or {}).get("text") or "") for s in ("me", "opponent")}
    paths = {s: path_kind(play["plans"][s], reanimators.get(s, set())) for s in ("me", "opponent")}
    # Regime weights from me on the play and on the draw, averaged.
    combo = 0.0
    for report in reports.values():
        for s in ("me", "opponent"):
            if paths[s] == "combo" and report["plans"][s]:
                curve = report["plans"][s][0].get("curve") or [0.0]
                combo = max(combo, curve[min(COMBO_TURN, len(curve)) - 1] / len(reports))
    late = sum(r.late for r in races.values()) / len(races)
    regimes = {"comboImminent": combo, "race": (1 - combo) * (1 - late), "attrition": (1 - combo) * late}
    first_me = sum(r.win for r in races.values()) / len(races)
    first_them = sum(r.lose for r in races.values()) / len(races)
    beatdown = "me" if first_me >= first_them else "opponent"
    cards = {s: key_cards(play["cards"][s]) for s in ("me", "opponent")}
    vulnerabilities = cross_vulnerabilities(me, them) + cross_vulnerabilities(them, me)
    sheet = MatchupSheet(me.name, them.name, races, speeds, consistency, best, paths, regimes, beatdown, cards,
                         sorted(vulnerabilities, key=lambda v: -v.value), engine)
    sheet.sentences = describe(sheet, first_me, first_them)
    return sheet


def describe(sheet: MatchupSheet, first_me: float, first_them: float) -> list[str]:
    names = {"me": sheet.me, "opponent": sheet.them}
    play, draw = sheet.races["play"], sheet.races["draw"]
    lines = [
        f"{sheet.me} kills first in {_pct(first_me)} of games and {sheet.them} in {_pct(first_them)}; "
        f"{_pct((play.late + draw.late) / 2)} reach the late game. {names[sheet.beatdown]} is the beatdown.",
        f"Model score for {sheet.me}: {_pct(sheet.model)} (on the play {_pct(play.score)}, on the draw "
        f"{_pct(draw.score)}).",
    ]
    regimes = sheet.regimes
    if regimes["comboImminent"] >= 0.05:
        combo = names["me" if sheet.paths["me"] == "combo" else "opponent"]
        lines.append(f"Regimes: combo imminent {_pct(regimes['comboImminent'])} ({combo}'s line online by its turn "
                     f"{COMBO_TURN}), race {_pct(regimes['race'])}, attrition {_pct(regimes['attrition'])}.")
    else:
        lines.append(f"Regimes: race {_pct(regimes['race'])}, attrition {_pct(regimes['attrition'])}.")
    for side in ("me", "opponent"):
        cards = sheet.key_cards[side]
        if cards:
            lines.append(f"Key cards for {names[side]}: " + "; ".join(
                f"{c['card']} ({short_reason(c['card'], c['reason'])})" if c["reason"] else c["card"]
                for c in cards) + ".")
    for v in sheet.vulnerabilities[:3]:
        if v.value < 0.01:
            continue
        victim = sheet.them if v.actor == sheet.me else sheet.me
        unit = "of its cards feed on the graveyard" if v.kind == "graveyardHate" else "points of its key mana on time"
        copies = f"{v.copies} cop{'y' if v.copies == 1 else 'ies'}"
        lines.append(f"{v.actor}'s {SCENARIO_WORDS[v.kind]} ({copies}, {_pct(v.p_held)} held by turn "
                     f"{SEEN_BY}) hits {victim}: one hit costs {round(100 * v.cost)} {unit}.")
    if sheet.engine is not None:
        low, high = sheet.engine.interval
        inside = low <= sheet.model <= high
        lines.append(f"Engine ({sheet.engine.agent}, {sheet.engine.games} paired games): {sheet.me} scores "
                     f"{_pct(sheet.engine.score)} [{_pct(low)}–{_pct(high)}]; gap model − Engine "
                     f"{round(100 * (sheet.gap or 0.0)):+d} points, {'inside' if inside else 'outside'} the interval.")
    return lines
