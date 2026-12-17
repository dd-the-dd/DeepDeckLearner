"""One line against the opponent's answers, turn by turn (T1..T5): in play, fatal, cut, and the big cuts.

Everything is read from the IR (never by card name):

- *in play* is the line's own curve (`plan.curve`), *fatal* the turn its kill lands (`plan.lethal.offset`
  turns later, unopposed);
- each answer (`cuts.answers_of`) against each piece it can remove (`cuts.feasible`), and *when* that removal
  counts:
  - a setup piece of a stopper line (Karn, Torpor Orb keep Phyrexian Dreadnought's enter trigger off) only
    matters while the threat enters: an instant-speed answer kills it **in response**, the threat is lost
    with it (a big cut, two cards for one); once the threat is in play, removing the stopper does nothing;
  - another setup piece is cut **before** the line is cast (the line waits for another copy);
  - the threat (or the token it makes) is cut **after** it lands and before its kill: slowed when another
    copy of it is in hand by then, a small cut (one card for one) otherwise;
- when each answer is usable during the victim's turn T (`interaction.availability`).

Per landing turn t, the opponent plays its best usable answer: a response cut when it holds one as the line
lands, else a cut before the kill. Answers are taken as independent (the product of their misses); a cut's
own curve is its share of the hazard. The protections are the other alternative of the cut piece (Torpor Orb
beside Karn: a response cut on Karn does nothing) and a second copy of the threat.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import log
from typing import Any

from .cuts import Answer, Target, answers_of, draw_sources, feasible, targets_of
from .interaction import at_least
from .line_odds import seen_cards

HORIZON = 5
VERB = {"discard": "takes", "damage": "kills", "shrink": "kills", "destroy": "destroys", "exile": "exiles", "bounce": "bounces",
        "counter": "counters", "stopper": "stops"}


@dataclass
class _Hit:
    card: str
    target: Target
    answer: Answer
    timing: str
    """response (a setup piece as the threat enters), before (a setup piece), after (the threat in play)."""
    group: Any


def _pct(p: float) -> str:
    return f"{round(100 * p)}%"


def _curve(values: Sequence[float], horizon: int) -> list[float]:
    out = [float(v) for v in values[:horizon]]
    return out + [out[-1] if out else 0.0] * (horizon - len(out))


def _hits(actor: Any, victim: Any, line: Any, turn: int) -> tuple[list[_Hit], list[dict[str, str]]]:
    """The answers of `actor` that can remove a piece of `line`, with their timing; and the answers that can't,
    with why (one per card)."""
    sources = draw_sources(list(victim.cards.values())).castable(turn)
    best_power = max((float(c["power"]) for c in actor.cards.values() if str(c.get("power") or "").isdigit()), default=0.0)
    deploys = [g for g in line.groups if g.phase == "deploy"]
    hits: list[_Hit] = []
    misses: dict[str, str] = {}
    for name, card in sorted(actor.cards.items()):
        answers = [a for a in answers_of(card) if a.effect not in {"stopper", "discard"}]
        takes = [a for a in answers_of(card) if a.effect == "discard"]
        found = False
        for answer in takes[:1]:
            # A discard takes the line's most indispensable piece still in hand: the one with the fewest
            # copies to replace it (every alternative of its group counted).
            best: tuple[int, Any, Target] | None = None
            for group in line.groups:
                copies = sum(victim.search.deck.copies.get(c, 0) for c in set(group.cards()))
                for piece in sorted(set(group.cards())):
                    if piece not in victim.cards:
                        continue
                    target = targets_of(victim.cards[piece])[0]
                    ok, why = feasible(answer, target)
                    if not ok:
                        misses.setdefault(name, why)
                    elif best is None or copies < best[0]:
                        best = (copies, group, target)
            if best is not None:
                hits.append(_Hit(name, best[2], answer, "before", best[1]))
                found = True
        if not answers and not found:
            continue
        for group in line.groups:
            for piece in sorted(set(group.cards())):
                if piece not in victim.cards:
                    continue
                for target in targets_of(victim.cards[piece]):
                    for answer in answers:
                        ok, why = feasible(answer, target, best_power=best_power) if answer.once else (False, "")
                        if not ok and answer.opponent_events and sources.cards:
                            ok, why2 = feasible(answer, target, best_power=best_power, burst=sources.burst)
                            why = why or why2
                        if not ok:
                            if why and name not in misses:
                                misses[name] = why
                            continue
                        if group.phase == "setup" and deploys:
                            if group.role == "stopper" and not answer.instant:
                                misses.setdefault(name, f"{piece} only matters while the threat enters, and "
                                                        f"{name} can't be cast in response")
                                continue
                            timing = "response" if group.role == "stopper" else "before"
                        else:
                            timing = "after"
                        hits.append(_Hit(name, target, answer, timing, group))
                        found = True
        if found:
            misses.pop(name, None)
    return hits, [{"card": n, "reason": w} for n, w in sorted(misses.items())]


def _threat_copies(victim: Any, line: Any) -> int:
    deploy = [g for g in line.groups if g.phase == "deploy"]
    return sum(victim.search.deck.copies.get(c, 0) for g in deploy for c in set(g.cards()))


def _alt_copies(victim: Any, hit: _Hit) -> int:
    """Copies of the other alternatives of the cut piece's group (Torpor Orb beside Karn)."""
    return sum(victim.search.deck.copies.get(c, 0) for c in set(hit.group.cards()) if c != hit.target.card)


def _union(ps: Mapping[str, float]) -> float:
    miss = 1.0
    for p in ps.values():
        miss *= 1.0 - min(1.0, p)
    return 1.0 - miss


class LineCuts:
    """When `actor`'s answers cut `victim`'s line `index`, for a landing turn."""

    def __init__(self, actor: Any, victim: Any, index: int, answering: Mapping[str, Any]) -> None:
        self.victim, self.answering = victim, answering
        self.line, self.plan = victim.lines[index], victim.plans[index]
        self.lethal = self.plan.get("lethal") or {}
        self.delay: int | None = self.lethal.get("offset")
        self.typical = self.plan.get("typicalTurn") or HORIZON
        self.hits, self.misses = _hits(actor, victim, self.line, self.typical)

    def ready(self, card: str, turn: int, instant: bool) -> float:
        """P(usable by the victim's turn `turn`); a sorcery-speed answer by the actor's turn before it."""
        entry = self.answering.get(card)
        if entry is None or turn < 1:
            return 0.0
        curve = entry.ready
        k = turn if instant else turn - 1
        return float(curve[min(k, len(curve)) - 1]) if k >= 1 else 0.0

    def alt(self, hit: _Hit, t: int) -> float:
        copies = _alt_copies(self.victim, hit)
        deck = self.victim.search.deck
        return at_least(copies, deck.size, seen_cards(t, self.victim.search.on_the_play)) if copies else 0.0

    def odds(self, t: int, until: int) -> dict[str, dict[str, float]]:
        """For a line landing on turn t: per timing, per answering card, P(it cuts by turn `until`)."""
        out: dict[str, dict[str, float]] = {"response": {}, "before": {}, "after": {}}
        delay = self.delay
        kill = t + (delay or 0)
        for hit in self.hits:
            if hit.timing in {"response", "before"}:
                p = self.ready(hit.card, t, hit.answer.instant) * (1.0 - self.alt(hit, t))
            else:
                k = min(until, kill)
                if delay == 0 and not hit.answer.instant:
                    k = t - 1
                p = self.ready(hit.card, k, hit.answer.instant)
            out[hit.timing][hit.card] = max(out[hit.timing].get(hit.card, 0.0), p)
        return out

    def cut_by(self, t: int, until: int) -> float:
        """P(the line landing on turn t is cut by turn `until`)."""
        return _union(per_card(self.odds(t, until)))

    def fatal_by(self, t: int, until: int) -> float:
        """P(the line landing on turn t has killed by turn `until`): its kill turn is reached, not cut before."""
        if self.delay is None or t + self.delay > until:
            return 0.0
        return 1.0 - self.cut_by(t, t + self.delay)


def per_card(o: Mapping[str, Mapping[str, float]]) -> dict[str, float]:
    cards: dict[str, float] = {}
    for by in o.values():
        for card, p in by.items():
            cards[card] = max(cards.get(card, 0.0), p)
    return cards


def summary(victim: Any, models: Sequence[LineCuts], *, horizon: int = HORIZON) -> dict[str, Any]:
    """Over the victim's sampled library orders (`UnionOdds.turns`: each line's online turn per order):
    P(some line has killed by T) and P(some line landed by T and every landed line is cut by T).
    Lines that landed in one order are taken as independent against the answers."""
    turns = victim.odds.turns
    any_fatal, all_cut = [0.0] * horizon, [0.0] * horizon
    for row in turns:
        for T in range(1, horizon + 1):
            landed = [(m, t) for m, t in zip(models, row, strict=False) if t is not None and t <= T]
            if not landed:
                continue
            alive = 1.0
            every = 1.0
            for m, t in landed:
                alive *= 1.0 - m.fatal_by(t, T)
                every *= m.cut_by(t, T)
            any_fatal[T - 1] += 1.0 - alive
            all_cut[T - 1] += every
    n = max(1, len(turns))
    return {"horizon": horizon, "anyFatal": [round(v / n, 4) for v in any_fatal],
            "allCut": [round(v / n, 4) for v in all_cut], "samples": len(turns)}


def versus(actor: Any, victim: Any, index: int, answering: Mapping[str, Any], *, horizon: int = HORIZON,
           model: LineCuts | None = None) -> dict[str, Any]:
    """`victim`'s line `index` against `actor`'s answers (`answering`: `matchup_report.answering(actor, victim)`)."""
    m = model or LineCuts(actor, victim, index, answering)
    line, plan, lethal, delay, typical = m.line, m.plan, m.lethal, m.delay, m.typical
    hits, misses = m.hits, m.misses
    drop = _curve(plan["curve"], horizon)
    size, play = victim.search.deck.size, victim.search.on_the_play
    threats = _threat_copies(victim, line)
    nxt = next((g.cards()[0] for g in line.groups if g.phase == "deploy"), "the next piece")
    threat = str(line.goal[0]) if line.goal else next((g.cards()[0] for g in line.groups if g.phase == "deploy"), "the line")
    odds, union = m.odds, _union

    lands = [drop[0]] + [max(0.0, drop[t] - drop[t - 1]) for t in range(1, horizon)]
    fatal, cut, big = [0.0] * horizon, [0.0] * horizon, [0.0] * horizon
    shares: dict[tuple[str, str], list[float]] = {}
    for T in range(1, horizon + 1):
        for t in range(1, T + 1):
            mass = lands[t - 1]
            if mass <= 0:
                continue
            o = odds(t, T)
            c = per_card(o)
            p_cut = union(c)
            cut[T - 1] += mass * p_cut
            big[T - 1] += mass * union(o["response"])
            if delay is not None and t + delay <= T:
                fatal[T - 1] += mass * m.fatal_by(t, T)
            hazard = {k: -log(max(1e-9, 1.0 - min(0.999999, v))) for k, v in c.items()}
            total = sum(hazard.values())
            if total <= 0:
                continue
            for card, h in hazard.items():
                if h <= 0:
                    continue
                left = c[card]
                for timing in ("response", "before", "after"):
                    p = min(left, o[timing].get(card, 0.0))
                    if p <= 0:
                        continue
                    left -= p
                    row = shares.setdefault((card, timing), [0.0] * horizon)
                    row[T - 1] += mass * p_cut * h / total * p / c[card]

    rows: list[dict[str, Any]] = []
    for hit in hits:
        key = (hit.card, hit.timing)
        if key not in shares or any(r["key"] == key for r in rows):
            continue
        verb = VERB.get(hit.answer.effect, "removes")
        if hit.timing == "response":
            outcome = "big"
            text = (f"{hit.card} {verb} {hit.target.describe()} in response to {threat}: nothing stops "
                    f"{threat}'s enter trigger any more, both are lost (2 cards for 1).")
        elif hit.answer.effect == "discard":
            copies = sum(victim.search.deck.copies.get(c, 0) for c in set(hit.group.cards()))
            later = at_least(copies, size, seen_cards(typical, play), 2)
            outcome = "slow" if later >= 0.5 else "small"
            text = (f"{hit.card} takes {hit.target.card} from your hand before it is cast: the line's scarcest piece "
                    f"({copies} copies); another one is in hand by then in {_pct(later)} of games.")
        elif hit.timing == "before":
            outcome = "small"
            text = (f"{hit.card} {verb} {hit.target.describe()} before {nxt} is cast: the line waits for another "
                    f"{hit.target.card}.")
        else:
            later = at_least(threats, size, seen_cards(typical + 1, play), 2)
            outcome = "slow" if later >= 0.5 else "small"
            text = (f"{hit.card} {verb} {hit.target.describe()} after it lands: 1 card for 1; another copy is in "
                    f"hand by then in {_pct(later)} of games.")
        rows.append({"key": key, "card": hit.card, "target": hit.target.name, "timing": hit.timing,
                     "outcome": outcome, "curve": [round(v, 4) for v in shares[key]], "text": text})
    rows.sort(key=lambda r: -float(r["curve"][-1]))
    for r in rows:
        r.pop("key")

    protections = []
    seen_alt: set[str] = set()
    for hit in hits:
        if hit.timing != "response" or hit.target.card in seen_alt or not _alt_copies(victim, hit):
            continue
        seen_alt.add(hit.target.card)
        others = sorted(c for c in set(hit.group.cards()) if c != hit.target.card)
        protections.append({"cards": others, "converts": "big>none",
                            "curve": [round(m.alt(hit, t), 4) for t in range(1, horizon + 1)],
                            "text": f"{' or '.join(others)} in play as well: killing {hit.target.card} in response "
                                    f"no longer loses {threat}."})
    if threats >= 2 and any(h.timing == "after" for h in hits):
        protections.append({"cards": [threat], "converts": "small>slow",
                            "curve": [round(at_least(threats, size, seen_cards(t + 1, play), 2), 4)
                                      for t in range(1, horizon + 1)],
                            "text": f"A second {threat} in hand: a cut on the first one only slows the line."})
    return {
        "horizon": horizon,
        "drop": [round(v, 4) for v in drop],
        "fatal": [round(v, 4) for v in fatal] if delay is not None else None,
        "cut": [round(v, 4) for v in cut],
        "bigCut": [round(v, 4) for v in big],
        "delay": delay,
        "delayText": lethal.get("text"),
        "cuts": rows,
        "misses": misses,
        "protections": protections,
    }
