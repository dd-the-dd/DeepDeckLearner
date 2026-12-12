"""The matchup report: verdict, plans, card values, slots and cuts of two decks' lines.

Everything the matchup page shows is computed here; the page only formats it.

- `UnionOdds`: P(at least one of a side's lines is online by turn T), sampled over shared library
  orders (common random numbers), for the real deck, the deck with some cards blanked, or a subset of
  the lines. Blanking keeps the deck size, so a card's *drop* is what its copies are worth.
- `matchup_report`: both sides' searches (`LineSearch` + its lines, me on the play means the opponent
  on the draw), the compiled cards (for the IR answers of `cuts`) and the matchup analysis.
- `graph_view`, `detail_groups`: the effect graph folded into cards <-> resources for the Graph tab,
  and the synergies grouped by resource for the Details tab.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from math import comb
from typing import Any

from .cuts import Answer, EventSources, Target, answers_of, draw_sources, feasible, targets_of
from .interaction import (
    Exchange,
    Replay,
    at_least,
    availability,
    counter_value,
    counters_of,
    denial_value,
    denials_of,
    exchange,
    first_ready,
    invested,
    mine_seen,
    pitch_note,
    tax_value,
    taxes_of,
    use_of,
)
from .line_odds import DeckView, LineModel, seen_cards
from .line_sim import ConditionLine
from .lines import FoundLine, LineSearch, line_dict

BLANK = "(blank)"
SAMPLES = 1500
TOP_LINES = 8
GOOD = 0.03
"""A card is good here from 3 points of P(any line), or of the opponent's win chance it removes."""
TINY = 0.005
SIDES = ("me", "opponent")
VERB = {"damage": "kills", "shrink": "kills", "destroy": "destroys", "exile": "exiles", "bounce": "bounces",
        "counter": "counters", "stopper": "stops"}


def other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def first_at(curve: Sequence[float], p: float) -> int | None:
    return next((t for t, v in enumerate(curve, start=1) if v >= p), None)


def typical_turn(curve: Sequence[float]) -> int | None:
    """The first turn the line reaches half of its odds by the horizon."""
    return first_at(curve, curve[-1] / 2) if curve and curve[-1] > 0 else None


def blanked(deck: DeckView, cards: Iterable[str]) -> DeckView:
    copies = dict(deck.copies)
    for card in cards:
        n = copies.pop(card, 0)
        copies[BLANK] = copies.get(BLANK, 0) + n
    return replace(deck, copies=copies)


def at_least_one(copies: int, deck_size: int, seen: int) -> float:
    if copies <= 0 or deck_size <= 0:
        return 0.0
    seen = min(seen, deck_size)
    return 1.0 - comb(deck_size - copies, seen) / comb(deck_size, seen)


class UnionOdds:
    """P(some line online by turn T) for one side, sampled over shared library orders."""

    def __init__(self, search: LineSearch, lines: Sequence[FoundLine], *, samples: int = SAMPLES, seed: int = 7) -> None:
        self.search = search
        self.lines = list(lines)
        self.horizon = search.horizon
        rng = random.Random(seed)
        library = [n for n, k in search.deck.copies.items() for _ in range(k)]
        self.orders: list[list[str]] = []
        for _ in range(samples if self.lines else 0):
            rng.shuffle(library)
            self.orders.append(list(library))
        self.turns = self._line_turns()
        self.base = self.curve(self._union(set(range(len(self.lines)))))

    def _conditions(self, deck: DeckView) -> dict[int, ConditionLine]:
        return {i: ConditionLine(self.search.graph, self.search.side, deck, line.groups, line.condition, line.goal[0])
                for i, line in enumerate(self.lines) if line.condition}

    def _line_first(self, model: LineModel, order: Sequence[str], until: int) -> int | None:
        for turn in range(1, until + 1):
            n = seen_cards(turn, self.search.on_the_play)
            new, prev = Counter(order[:n]), Counter(order[:n - 1])
            if model.possible(turn, model.capped(model.counts_of(prev)), model.capped(model.counts_of(new))):
                return turn
        return None

    def _line_turns(self) -> list[list[int | None]]:
        """Per order, the first turn of each line (the real deck)."""
        conditions = self._conditions(self.search.deck)
        out = []
        for order in self.orders:
            row: list[int | None] = []
            for i, line in enumerate(self.lines):
                if i in conditions:
                    row.append(conditions[i].first_turn(order, self.horizon, self.search.on_the_play, 7))
                else:
                    row.append(self._line_first(line.model, order, self.horizon))
            out.append(row)
        return out

    def _union(self, keep: set[int]) -> list[int | None]:
        return [min((t for i, t in enumerate(row) if i in keep and t is not None), default=None) for row in self.turns]

    def curve(self, turns: Sequence[int | None]) -> list[float]:
        if not turns:
            return [0.0] * self.horizon
        return [round(sum(1 for t in turns if t is not None and t <= h) / len(turns), 4)
                for h in range(1, self.horizon + 1)]

    def without_lines(self, cut: set[int]) -> list[float]:
        return self.curve(self._union(set(range(len(self.lines))) - cut))

    def without_cards(self, cards: set[str]) -> list[float]:
        """The union with these cards' copies blanked (the lines stay those of the real deck)."""
        if not self.lines:
            return [0.0] * self.horizon
        deck = blanked(self.search.deck, cards)
        models = [LineModel(line.groups, deck, self.horizon) for line in self.lines]
        conditions = self._conditions(deck)
        turns: list[int | None] = []
        for order in self.orders:
            o = [BLANK if c in cards else c for c in order]
            best = None
            for cond in conditions.values():
                t = cond.first_turn(o, self.horizon, self.search.on_the_play, 7)
                if t is not None and (best is None or t < best):
                    best = t
            until = (best - 1) if best is not None else self.horizon
            for i, model in enumerate(models):
                if i in conditions or until < 1:
                    continue
                t = self._line_first(model, o, until)
                if t is not None:
                    until, best = t - 1, t
            turns.append(best)
        return self.curve(turns)


# -- one side's lines ------------------------------------------------------------------------


@dataclass
class Side:
    key: str
    search: LineSearch
    lines: list[FoundLine]
    cards: dict[str, dict[str, Any]]
    """Main-deck compiled cards by name, with `copies`."""
    odds: UnionOdds
    plans: list[dict[str, Any]]


def main_deck(compiled: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for card in compiled:
        if card.get("isSideboard"):
            continue
        name = str(card["name"])
        if name in out:
            out[name]["copies"] += 1
        else:
            out[name] = {**card, "copies": 1}
    return out


def plan(line: FoundLine, deck: DeckView, rank: int) -> dict[str, Any]:
    data = line_dict(line, deck, rank)
    steps = []
    for group, step in zip(sorted(line.groups, key=lambda g: g.phase != "setup"), data["steps"], strict=False):
        steps.append({**step, "cards": list(group.cards())})
    steps += data["steps"][len(steps):]
    return {
        "id": data["id"], "rank": rank, "label": data["label"], "curve": data["curve"],
        "firstTurn": data["earliestTurn"], "turn50": first_at(data["curve"], 0.5),
        "typicalTurn": typical_turn(data["curve"]), "method": data["method"],
        "cards": sorted({c for g in line.groups for c in g.cards()}), "steps": steps,
        "mana": {"setup": data["mana"]["setup"], "deploy": data["mana"]["deploy"]}, "notes": data["notes"],
    }


def build_side(key: str, search: LineSearch, lines: Sequence[FoundLine], compiled: Sequence[Mapping[str, Any]],
               *, samples: int = SAMPLES) -> Side:
    top = list(lines[:TOP_LINES])
    return Side(key, search, top, main_deck(compiled), UnionOdds(search, top, samples=samples),
                [plan(line, search.deck, i) for i, line in enumerate(top, start=1)])


# -- cuts ------------------------------------------------------------------------------------------


@dataclass
class Cut:
    side: str
    card: str
    line: int
    target: Target
    answer: Answer
    weight: float
    """1 when the answer works on its own; P(the opponent causes its event) when it needs their help."""


def _targets(side: Side, line: FoundLine) -> list[Target]:
    out = []
    for card in sorted({c for g in line.groups for c in g.cards()}):
        if card in side.cards:
            out.extend(targets_of(side.cards[card]))
    return out


def find_cuts(actor: Side, victim: Side) -> tuple[list[Cut], dict[str, list[str]], EventSources]:
    """Feasible cuts of `actor`'s cards on `victim`'s lines, and why the others fail (by card)."""
    sources = draw_sources(list(victim.cards.values()))
    best_power = max((float(c["power"]) for c in actor.cards.values() if str(c.get("power") or "").isdigit()), default=0.0)
    size = victim.search.deck.size
    cuts: list[Cut] = []
    misses: dict[str, list[str]] = defaultdict(list)
    for name, card in sorted(actor.cards.items()):
        for answer in answers_of(card):
            for index, line in enumerate(victim.lines):
                turn = victim.plans[index]["typicalTurn"] or victim.search.horizon
                p_event = sources.probability(size, seen_cards(turn, victim.search.on_the_play)) \
                    if "cardDrawn" in answer.opponent_events else 0.0
                found: tuple[float, Target] | None = None
                for target in _targets(victim, line):
                    weight = 0.0
                    if answer.once:
                        ok, why = feasible(answer, target, best_power=best_power)
                        weight = 1.0 if ok else 0.0
                    else:
                        ok, why = False, ""
                    if not ok and p_event > 0:
                        extra = sources.burst - (0 if answer.once else 1)
                        ok2, why2 = feasible(answer, target, best_power=best_power, burst=max(0.0, extra))
                        weight, why = (p_event, why) if ok2 else (0.0, why or why2)
                    if weight > 0 and (found is None or weight > found[0]):
                        found = (weight, target)
                    elif weight == 0 and "can't" in why and why not in misses[name]:
                        misses[name].append(why)
                if found:
                    cuts.append(Cut(actor.key, name, index, found[1], answer, round(found[0], 4)))
    best: dict[tuple[str, int], Cut] = {}
    for cut in cuts:
        key = (cut.card, cut.line)
        if key not in best or cut.weight > best[key].weight:
            best[key] = cut
    return list(best.values()), misses, sources


def removed_share(victim: Side, cuts: Sequence[Cut]) -> tuple[float, float]:
    """(points of P(any line by the horizon) the cuts remove, weighted by how reliable they are; the same
    as a share of the victim's whole chance)."""
    if not cuts or not victim.lines:
        return 0.0, 0.0
    weights: dict[int, float] = {}
    for cut in cuts:
        weights[cut.line] = max(weights.get(cut.line, 0.0), cut.weight)
    base = victim.odds.base[-1]
    removed = base - victim.odds.without_lines(set(weights))[-1]
    mass = {i: victim.plans[i]["curve"][-1] for i in weights}
    total = sum(mass.values())
    mean = sum(weights[i] * mass[i] for i in weights) / total if total else 0.0
    points = max(0.0, removed) * mean
    return round(points, 4), round(points / base, 4) if base else 0.0


# -- card values -------------------------------------------------------------------------------------


def slots(side: Side) -> list[tuple[str, ...]]:
    """Groups of cards that fill the same piece of a line (the alternatives of one Group)."""
    found: dict[tuple[str, ...], None] = {}
    for line in side.lines:
        for group in line.groups:
            cards = tuple(sorted(c for c in group.cards() if c in side.search.deck.copies))
            if len(cards) > 1:
                found[cards] = None
    return list(found)


def _pts(p: float) -> str:
    points = round(p * 100)
    return "−<1 pt" if points < 1 else f"−{points} pt{'s' if points != 1 else ''}"


@dataclass
class Answering:
    """How one of my cards answers the opponent: when it is usable, what it costs, its interaction values."""

    use: Any
    """`interaction.Use`, or None when the card has no interacting rule."""
    ready: list[float]
    """P(I can use it during their turn T)."""
    results: list[Any]
    """`interaction.Result` of its land denial, attack tax and counter."""


def answering(me: Side, them: Side) -> dict[str, Answering]:
    """My answers: their timing (`interaction.availability`) and their denial, tax and counter values."""
    out: dict[str, Answering] = {}
    replay: Replay | None = None
    size = me.search.deck.size
    horizon = them.search.horizon
    for name, copies in sorted(me.search.deck.copies.items()):
        card = me.cards.get(name)
        profile = (me.search.cards.get(name) or {}).get("profile") or {}
        if card is None:
            continue
        use = use_of(card, profile)
        if use is None:
            continue
        ready = availability(me, use, horizon)
        results = []
        denials, taxes, counters = denials_of(card), taxes_of(card), counters_of(card)
        if them.lines and (denials or taxes or counters):
            replay = replay or Replay(them)
            if denials:
                results.append(denial_value(replay, denials[0], copies, size, ready))
            if taxes:
                results.append(tax_value(replay, taxes[0], copies, size))
            if counters:
                results.append(counter_value(replay, counters[0], int(profile.get("counterTax") or 0), ready))
        out[name] = Answering(use, ready, results)
    return out


def timed_removed(victim: Side, cuts: Sequence[Cut], ready: Sequence[float] | None) -> float:
    """Points of the victim's P(any line by the horizon) the cuts remove (`removed_share`), counting a
    sample only when the answer is usable by the turn their first line comes (`ready`: P(usable during
    their turn T); None: always in time), times how reliable the cuts are."""
    if not cuts or not victim.lines:
        return 0.0
    weights: dict[int, float] = {}
    for cut in cuts:
        weights[cut.line] = max(weights.get(cut.line, 0.0), cut.weight)
    mass = {i: victim.plans[i]["curve"][-1] for i in weights}
    total = sum(mass.values())
    reliable = sum(weights[i] * mass[i] for i in weights) / total if total else 0.0
    every = set(range(len(victim.lines)))
    before, after = victim.odds._union(every), victim.odds._union(every - set(weights))
    removed = 0.0
    for u0, u1 in zip(before, after, strict=True):
        if u0 is None or u1 is not None:
            continue  # no line by the horizon, or another line still comes by then
        w = 1.0 if ready is None else ready[min(u0, len(ready)) - 1]
        removed += w * reliable
    return round(removed / len(before), 4) if before else 0.0


def superseded(cut: Cut, answers: Mapping[str, Answering]) -> bool:
    """A cut valued by the interaction model instead: a counter, or a land destroyed by a land-denial card."""
    answer = answers.get(cut.card)
    kinds = {r.kind for r in answer.results} if answer else set()
    return (cut.answer.effect == "counter" and "counter" in kinds) or ("Land" in cut.target.types and "denial" in kinds)


def average_exchange(trades: Sequence[tuple[Exchange, float]]) -> Exchange | None:
    """The exchanges of a card's cuts, averaged by the odds of the lines they cut; named after the likeliest."""
    total = sum(w for _, w in trades)
    if not trades or total <= 0:
        return None
    best = max(trades, key=lambda t: t[1])[0]
    return Exchange(sum(e.cards * w for e, w in trades) / total, sum(e.mana * w for e, w in trades) / total, best.against)


def card_values(me: Side, them: Side, my_cuts: Sequence[Cut], their_cuts: Sequence[Cut],
                misses: Mapping[str, Sequence[str]], sources: EventSources,
                anti: Mapping[str, Sequence[str]], cast_turns: Mapping[str, int | None],
                answers: Mapping[str, Answering] | None = None,
                ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    answers = answers or {}
    base = me.odds.base
    slot_rows: list[dict[str, Any]] = []
    slot_drop: dict[str, tuple[tuple[str, ...], float, float]] = {}
    for cards in slots(me):
        curve = me.odds.without_cards(set(cards))
        drop4, drop6 = round(base[min(3, len(base) - 1)] - curve[min(3, len(curve) - 1)], 4), round(base[-1] - curve[-1], 4)
        slot_rows.append({"cards": list(cards), "drop4": drop4, "drop6": drop6,
                          "lines": [p["id"] for p in me.plans if set(cards) <= set(p["cards"])]})
        for card in cards:
            if card not in slot_drop or drop6 > slot_drop[card][2]:
                slot_drop[card] = (cards, drop4, drop6)
    rows: list[dict[str, Any]] = []
    # Pitch odds are shown by the turn their fastest line usually comes.
    pitch_turn = min((p["typicalTurn"] for p in them.plans if p["typicalTurn"]), default=2)
    for name, copies in me.search.deck.copies.items():
        curve = me.odds.without_cards({name})
        drop4 = round(base[min(3, len(base) - 1)] - curve[min(3, len(curve) - 1)], 4)
        drop6 = round(base[-1] - curve[-1], 4)
        in_lines = [p for p in me.plans if name in p["cards"]]
        answer = answers.get(name)
        mine = [c for c in my_cuts if c.card == name and not superseded(c, answers)]
        ready = answer.ready if answer else None
        cut_points = timed_removed(them, mine, ready)
        in_time = cut_points
        late_note = None
        if mine and answer is not None:
            # Held but not yet castable: the timing note is about mana and routes, not about drawing it.
            held = [at_least(copies, me.search.deck.size, mine_seen(t)) for t in range(1, them.search.horizon + 1)]
            anytime = timed_removed(them, mine, held)
            land = bool(((me.search.cards.get(name) or {}).get("profile") or {}).get("isLand"))
            if anytime >= TINY and cut_points < anytime / 2:
                turns = sorted({them.plans[c.line]["typicalTurn"] or them.search.horizon for c in mine})
                span = f"T{turns[0]}" + (f"–T{turns[-1]}" if turns[-1] != turns[0] else "")
                ready_turn = first_ready(answer.ready)
                when = f"ready by T{ready_turn}" if ready_turn else f"rarely ready by T{them.search.horizon}"
                verb = "/".join(sorted({VERB[c.answer.effect] for c in mine}))
                late_note = (f"{'mostly a land: ' if land else ''}{verb} at {answer.use.mana_total} mana ({when})"
                             f" comes after their {span} lines: {_pts(cut_points)} instead of {_pts(anytime)} if castable on time")
        trades: list[tuple[Exchange, float]] = []
        results = answer.results if answer else []
        if answer is not None:
            trades = [(exchange(answer.use, them, c.line, c.target.card, c.answer.effect),
                       them.plans[c.line]["curve"][-1] * c.weight) for c in mine]
            for result in results:
                for line, pieces in result.pieces.items():
                    piece = min(pieces, key=lambda p: invested(them, line, p, "counter")[1])  # noqa: B023
                    trades.append((exchange(answer.use, them, line, piece, "counter"), them.plans[line]["curve"][-1]))
        trade = average_exchange(trades)
        factor = trade.factor() if trade else 1.0
        values = [r.as_dict() for r in results]
        for value in values:
            if value["kind"] == "counter":
                value["value"] = round(value["value"] * factor, 4)
        cut_points = round(cut_points * factor, 4)
        interactions = ([{"kind": "removal", "value": cut_points, "drop4": None, "drop6": None, "text": ""}] if mine else []) \
            + values
        cut_points = round(cut_points + sum(v["value"] for v in values), 4)
        exposed = sorted({c.card for c in their_cuts if c.target.card == name})
        reasons: list[str] = []
        good = max(drop4, drop6) >= GOOD or cut_points >= GOOD
        if max(drop4, drop6) >= GOOD:
            reasons.append(f"carries lines {', '.join('#' + str(p['rank']) for p in in_lines)}" if in_lines
                           else "mana for the lines")
        if mine:
            names = sorted({c.target.name for c in mine})
            targets = names[:3] + ([f"{len(names) - 3} more"] if len(names) > 3 else [])
            verbs = sorted({VERB[c.answer.effect] for c in mine})
            piece_copies = sum({c.target.card: them.search.deck.copies.get(c.target.card, 0) for c in mine}.values())
            only = " only" if in_time < GOOD else ""
            reasons.append(f"{'/'.join(verbs)} {', '.join(targets)} ({piece_copies} cop{'y' if piece_copies == 1 else 'ies'})"
                           f"{only}: {_pts(in_time)} of their win chance by T{them.search.horizon}, in time")
            if any(c.weight < 1 for c in mine):
                reasons.append(sources.text())
        if late_note:
            reasons.append(late_note)
        pitch = pitch_note(me, answer.use, pitch_turn) if answer is not None and (mine or results) else None
        if pitch:
            reasons.append(pitch)
        reasons += [v["text"] for v in values if v["text"]]
        if trade:
            reasons.append(trade.text())
        if in_lines and drop6 < TINY and name in slot_drop:
            cards, _, slot6 = slot_drop[name]
            others = [c for c in cards if c != name]
            reasons.append(f"redundant with {', '.join(others)}; without all of them {_pts(slot6)} by T{me.search.horizon}")
        for why in list(misses.get(name, []))[:2]:
            if not mine or why not in reasons:
                reasons.append(why)
        if any(a.opponent_events for a in answers_of(me.cards.get(name, {"name": name}))) and not any(c.weight < 1 for c in mine):
            reasons.append(sources.text())
        reasons += [f"⚠ {text}" for text in anti.get(name, [])]
        if exposed:
            reasons.append("⚠ cut by " + ", ".join(exposed))
        good = good or cut_points >= GOOD
        land_answer = answer is not None and bool(((me.search.cards.get(name) or {}).get("profile") or {}).get("isLand"))
        if good:
            tone = "good"
        elif land_answer and not anti.get(name):
            tone = "neutral"  # a land first: a mana source with an option, not a bad removal
        elif (not in_lines or drop6 < TINY) and max(drop4, drop6) < GOOD / 2 and cut_points < GOOD / 2:
            tone = "bad"
            if not reasons or all(r.startswith("⚠") or r in misses.get(name, []) or r == sources.text() for r in reasons):
                reasons.insert(0, f"in no line by T{me.search.horizon}" + (" and cuts nothing" if misses.get(name) else ""))
        elif anti.get(name):
            tone = "bad"
        else:
            tone = "neutral"
        rows.append({"card": name, "copies": copies, "drop4": drop4, "drop6": drop6, "cutValue": cut_points,
                     "lines": [p["id"] for p in in_lines], "cuts": sorted({them.plans[c.line]["id"] for c in mine}),
                     "cutBy": exposed, "tone": tone, "reason": "; ".join(reasons),
                     "interactions": interactions,
                     "exchange": trade and {"cards": round(trade.cards, 2), "mana": round(trade.mana, 2),
                                            "against": trade.against}})
    rows.sort(key=lambda r: (-(max(r["drop4"], r["drop6"]) + r["cutValue"]), r["card"]))
    slot_rows.sort(key=lambda r: -r["drop6"])
    return rows, slot_rows


# -- the report ----------------------------------------------------------------------------------------


def verdict(side: Side, cuts_by: Sequence[Cut], cuts_on: Sequence[Cut], victim: Side) -> dict[str, Any]:
    base = side.odds.base
    best = max(side.plans, key=lambda p: p["curve"][-1], default=None)
    points, share = removed_share(victim, cuts_by)
    exposed_points, exposed_share = removed_share(side, cuts_on)
    return {
        "speed": first_at(base, 0.5), "anyCurve": base, "consistency": base[-1] if base else 0.0,
        "bestLine": best and {"id": best["id"], "label": best["label"], "p6": best["curve"][-1], "turn50": best["turn50"]},
        "interaction": {"share": share, "points": points, "cut": len({c.line for c in cuts_by}), "of": len(victim.lines)},
        "vulnerability": {"share": exposed_share, "points": exposed_points, "cut": len({c.line for c in cuts_on}),
                          "of": len(side.lines)},
    }


def cut_rows(cuts: Sequence[Cut], actor: Side, victim: Side, cast_turns: Mapping[str, int | None]) -> list[dict[str, Any]]:
    rows = []
    for cut in sorted(cuts, key=lambda c: (c.line, -c.weight, c.card)):
        p = victim.plans[cut.line]
        cast = cast_turns.get(cut.card)
        line_turn = p["typicalTurn"]
        rows.append({
            "side": actor.key, "card": cut.card, "line": p["id"], "lineLabel": p["label"], "pieces": [cut.target.card],
            "target": cut.target.name, "effect": cut.answer.effect, "weight": cut.weight,
            "text": f"{VERB[cut.answer.effect]} {cut.target.describe()}", "castTurn": cast, "lineTurn": line_turn,
            "inTime": cast is not None and line_turn is not None and cast <= line_turn,
        })
    return rows


def matchup_report(sides: Mapping[str, Side], analysis: Mapping[str, Any]) -> dict[str, Any]:
    """`sides`: `me` and `opponent` (`build_side`); `analysis`: `analyze_effect_graph` of the matchup graph."""
    me, them = sides["me"], sides["opponent"]
    cast = analysis.get("castLayer") or {}
    turns = {s: {c["card"]: c.get("turn80") for c in cast.get("cards", []) if c.get("side") == s} for s in SIDES}
    anti: dict[str, dict[str, list[str]]] = {s: defaultdict(list) for s in SIDES}
    for item in analysis.get("antiSynergies", []):
        anti[item["side"]][item["cards"][0]].append(item["text"])
    cuts, misses, sources = {}, {}, {}
    for actor, victim in ((me, them), (them, me)):
        cuts[actor.key], misses[actor.key], sources[actor.key] = find_cuts(actor, victim)
    cards, slot_rows = {}, {}
    for actor, victim in ((me, them), (them, me)):
        cards[actor.key], slot_rows[actor.key] = card_values(
            actor, victim, cuts[actor.key], cuts[victim.key], misses[actor.key], sources[actor.key],
            anti[actor.key], turns[actor.key], answering(actor, victim))
    return {
        "onThePlay": me.search.on_the_play,
        "horizon": me.search.horizon,
        "verdict": {s.key: verdict(s, cuts[s.key], cuts[other(s.key)], sides[other(s.key)]) for s in (me, them)},
        "plans": {s.key: s.plans for s in (me, them)},
        "cards": cards,
        "slots": slot_rows,
        "cuts": [*cut_rows(cuts["me"], me, them, turns["me"]), *cut_rows(cuts["opponent"], them, me, turns["opponent"])],
        "samples": len(me.odds.orders),
    }


# -- graph view and details -------------------------------------------------------------------------


def graph_view(graph: Mapping[str, Any]) -> dict[str, Any]:
    """Cards and resources, with typed links: produces, consumes, reads, targets (own side), cuts (other side)."""
    nodes = {n["id"]: n for n in graph["nodes"]}
    requires = {e["from"]: e["to"] for e in graph["edges"] if e["type"] == "requires"}

    def card_of(node_id: str | None, depth: int = 0) -> str | None:
        node = nodes.get(node_id or "")
        if not node or depth > 3:
            return None
        if node["type"] == "card":
            return str(node["id"])
        if node["type"] in {"ability", "cast"} and node.get("card"):
            return f"card:{node['side']}:{node['card']}"
        if node["type"] == "condition":
            return card_of(requires.get(str(node["id"])), depth + 1)
        return None

    edges: dict[tuple[str, str, str], dict[str, str]] = {}

    def add(card: str | None, resource: str, kind: str) -> None:
        if card and nodes.get(resource, {}).get("type") == "resource":
            if kind in {"targets", "consumes"} and card.split(":")[1] != nodes[resource]["side"]:
                kind = "cuts"
            edges.setdefault((card, resource, kind), {"source": card, "target": resource, "kind": kind})

    signals: dict[str, list[str]] = defaultdict(list)
    for e in graph["edges"]:
        if e["type"] == "signals":
            signals[e["to"]].append(e["from"])
    for e in graph["edges"]:
        kind = e["type"]
        if kind == "produces":
            add(card_of(e["from"]), e["to"], "produces")
        elif kind == "targets":
            add(card_of(e["from"]), e["to"], "targets")
        elif kind in {"consumes", "reads"}:
            add(card_of(e["to"]), e["from"], kind)
        elif kind == "moves" and e.get("via"):
            card = card_of(e["via"])
            add(card, e["from"], "consumes")
            add(card, e["to"], "produces")
        elif kind == "triggersOn":
            for resource in signals.get(e["from"], []):
                add(card_of(e["to"]), resource, "reads")
    used = {x for e in edges.values() for x in (e["source"], e["target"])}
    view_nodes = [{"id": n["id"], "label": n["label"], "kind": n["type"], "side": n["side"]}
                  for n in graph["nodes"] if n["id"] in used and n["type"] in {"card", "resource"}]
    return {"nodes": view_nodes, "edges": sorted(edges.values(), key=lambda e: (e["source"], e["target"], e["kind"]))}


def detail_groups(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    """All the synergies grouped by side and resource: who feeds it, who uses it, and how."""
    from .analysis import GraphIndex, _merge, synergies

    labels = {n["id"]: n["label"] for n in graph["nodes"]}
    groups: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: {"from": set(), "to": set(), "relations": set()})
    for item in _merge(synergies(GraphIndex(graph))):
        group = groups[(item["side"], item["resource"])]
        group["from"].add(item["cards"][0])
        group["to"].add(item["cards"][1])
        group["relations"].add(item["relation"])
    out = [{"side": side, "resource": labels.get(resource, resource), "from": sorted(g["from"]), "to": sorted(g["to"]),
            "relations": sorted(g["relations"])} for (side, resource), g in groups.items()]
    out.sort(key=lambda g: (-len(g["from"]) * len(g["to"]), g["side"], g["resource"]))
    return out
