"""The matchup report: verdict, plans, card values, slots and cuts of two decks' lines.

Everything the matchup page shows is computed here; the page only formats it.

- `UnionOdds`: P(at least one of a side's lines is online by turn T), sampled over shared library
  orders (common random numbers), for the real deck, the deck with some cards blanked, or a subset of
  the lines. Blanking keeps the deck size, so a card's *drop* is what its copies are worth: read on
  P(the plan is online by T2, T3, T4) (`EARLY_TURNS`, what an opening hand foresees), its long-term
  effect as the mean lethal-turn shift.
- `matchup_report`: both sides' searches (`LineSearch` + its lines, me on the play means the opponent
  on the draw), the compiled cards (for the IR answers of `cuts`) and the matchup analysis.
- `graph_view`, `detail_groups`: the effect graph folded into cards <-> resources for the Graph tab,
  and the synergies grouped by resource for the Details tab.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from math import comb
from typing import Any

from .cuts import (
    Answer,
    EventSources,
    Target,
    answers_of,
    draw_sources,
    feasible,
    targets_of,
    unread,
)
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
    spare_drop,
    tax_value,
    taxes_of,
    use_of,
)
from .lethal import (
    EARLY_TURNS,
    LETHAL_HORIZON,
    Clock,
    Removal,
    defense_for,
    first_at,
    lethal_curve,
    line_lethal,
    mean_turn,
)
from .line_odds import DeckView, seen_cards
from .line_sim import ConditionLine
from .lines import FoundLine, LineSearch, line_dict
from .locks import LockPlan, engine_lines, lock_lines, plan_lock
from .versus import LineCuts, summary, versus

BLANK = "(blank)"
SAMPLES = 1500
TOP_LINES = 8
GOOD = 0.03
"""A card is good here from 3 points of P(its plan online by T2, T3 or T4) its copies carry (the early
turns an opening hand foresees, `EARLY_TURNS`), or of the opponent's win chance or early plan it removes."""
TINY = 0.005
LATE = 0.25
"""A card that moves the mean lethal turn by a quarter turn or more is never 'bad': it matters late."""
SIDES = ("me", "opponent")
SPARE_TURN = 2
"""A utility land's spare land drop is reported by my turn 2."""
VERB = {"discard": "takes", "damage": "kills", "shrink": "kills", "destroy": "destroys", "exile": "exiles", "bounce": "bounces",
        "counter": "counters", "stopper": "stops"}


def other(side: str) -> str:
    return "opponent" if side == "me" else "me"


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
    """One side's lines over shared library orders: when each line is online, and when the opponent is dead.

    `turns[o][i]`: the first turn line `i` is online in order `o` (its threat installed: a clock, not a win),
    followed to the lethal horizon. `lethal_turns[o]`: the turn the deck's cumulative clock (`lethal.Clock`)
    has dealt 20, unopposed. `base` is P(opponent dead by T) (Monte Carlo); `deploy` P(some threat online by T).
    """

    def __init__(self, search: LineSearch, lines: Sequence[FoundLine], *, samples: int = SAMPLES, seed: int = 7,
                 horizon: int = LETHAL_HORIZON) -> None:
        self.search = search
        self.lines = list(lines)
        self.horizon = horizon
        self.deploy_horizon = search.horizon
        rng = random.Random(seed)
        library = [n for n, k in search.deck.copies.items() for _ in range(k)]
        self.orders: list[list[str]] = []
        for _ in range(samples):
            rng.shuffle(library)
            self.orders.append(list(library))
        self.clock = Clock(search, self.lines, horizon=horizon)
        engine = search.land_engine()
        if engine.active:
            for order in self.orders:
                engine.trace(order)  # kept: every card value and replay reads these orders again
        self.turns = [self.clock.row(order) for order in self.orders]
        self.lethal_turns = [self.clock.lethal(row, order).turn for row, order in zip(self.turns, self.orders, strict=True)]
        self.base = self.curve(self.lethal_turns)
        self.online = self._union(set(range(len(self.lines))))
        """Per order, the first turn the plan is online: some line assembled (a threat installed or a lock)."""
        self.deploy = self.curve(self.online)[:self.deploy_horizon]

    def _conditions(self, deck: DeckView) -> dict[int, ConditionLine]:
        return {i: ConditionLine(self.search.graph, self.search.side, deck, line.groups, line.condition, line.goal[0])
                for i, line in enumerate(self.lines) if line.condition}

    def _union(self, keep: set[int]) -> list[int | None]:
        """Per order, the first turn some kept line is online (a threat installed)."""
        return [min((t for i, t in enumerate(row) if i in keep and t is not None), default=None) for row in self.turns]

    def lethal_of(self, keep: set[int]) -> list[int | None]:
        """Per order, the lethal turn with only the kept lines."""
        return [self.clock.lethal([t if i in keep else None for i, t in enumerate(row)], order).turn
                for row, order in zip(self.turns, self.orders, strict=True)]

    def curve(self, turns: Sequence[int | None]) -> list[float]:
        return lethal_curve(turns, self.horizon)

    def without_lines(self, cut: set[int]) -> list[float]:
        return self.curve(self.lethal_of(set(range(len(self.lines))) - cut))

    def early(self, online: Sequence[int | None]) -> list[float]:
        """P(the plan is online by T) for T in `EARLY_TURNS`, from per-order online turns."""
        n = len(online)
        return [round(sum(1 for t in online if t is not None and t <= turn) / n, 4) if n else 0.0
                for turn in EARLY_TURNS]

    def turns_without_cards(self, cards: set[str]) -> list[int | None]:
        """Lethal turns with these cards' copies blanked (the lines stay those of the real deck)."""
        return self.blank(cards)[0]

    def blank(self, cards: set[str]) -> tuple[list[int | None], list[int | None]]:
        """Per order, (the lethal turn, the plan's online turn) with these cards' copies blanked, on the same
        shuffles as the real deck (the lines stay those of the real deck)."""
        if not self.lines:
            return [None] * len(self.orders), [None] * len(self.orders)
        deck = blanked(self.search.deck, cards)
        # Only the lines that use one of these cards move; the others keep their online turns.
        touched = [i for i, line in enumerate(self.lines)
                   if line.condition or any(c in line.model.class_of for c in cards)]
        # A card that feeds a growing threat (`Clock.feeders`) moves the clock even outside every line.
        if not touched and not cards & self.clock.feeders:
            return list(self.lethal_turns), list(self.online)
        # The real deck's line models give the same predicate: a blanked card is never counted, so every
        # class count stays within the blanked deck's copies and caps the same way; and their memos are
        # shared by every card value (a Commander list blanks some ninety cards per seat).
        models = {i: self.lines[i].model for i in touched}
        conditions = {i: c for i, c in self._conditions(deck).items() if i in models}
        engine = self.search.land_engine()
        # Blanking a card the land play-out never uses keeps each order's trace, minus that card.
        replay = engine.active and engine.relevant(cards)
        # An order where no blanked card is seen keeps its turns: the one-land-a-turn play and the clock
        # read the cards seen by the horizon only, and an engine trace that never shows them loses nothing.
        # A condition line's own play-out (no engine) and a replayed engine may dig deeper: always replayed.
        depth = seen_cards(self.clock.horizon, self.search.on_the_play)
        deep = replay or (not engine.active and bool(conditions))
        out: list[int | None] = []
        online: list[int | None] = []
        for k, (base, order) in enumerate(zip(self.turns, self.orders, strict=True)):
            if not deep and not any(c in cards for c in order[:depth]) and not (
                    engine.active and any(c in seen for seen in engine.trace(order).visible for c in cards)):
                out.append(self.lethal_turns[k])
                online.append(self.online[k])
                continue
            o = [BLANK if c in cards else c for c in order]
            row = list(base)
            trace = None
            if engine.active:
                trace = engine.trace(o, cache=False) if replay else engine.trace(order).without(cards)
            for i, model in models.items():
                goal = self.lines[i].goal
                if i in conditions:
                    turn = None if trace else conditions[i].first_turn(o, self.clock.horizon, self.search.on_the_play)
                    boosted = engine.names_first(trace, goal[0], self.clock.horizon) if trace else None
                else:
                    turn = self.clock.first(model, o, self.clock.horizon)
                    boosted = engine.first(model, trace, self.clock.horizon, goal) if trace else None
                row[i] = min((t for t in (turn, boosted) if t is not None), default=None)
            out.append(self.clock.lethal(row, o).turn)
            online.append(min((t for t in row if t is not None), default=None))
        return out, online

    def without_cards(self, cards: set[str]) -> list[float]:
        return self.curve(self.turns_without_cards(cards))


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


def plan(line: FoundLine, deck: DeckView, rank: int, lethal: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """`curve`: P(online by T), the threat installed; `lethal`: P(this line alone has killed by T), unopposed."""
    data = line_dict(line, deck, rank, lethal)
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
        **({"kind": lethal["kind"], "lethal": data["lethal"]} if lethal is not None else {}),
    }


def build_side(key: str, search: LineSearch, lines: Sequence[FoundLine], compiled: Sequence[Mapping[str, Any]],
               *, samples: int = SAMPLES) -> Side:
    search.set_definitions(compiled)
    # Lock lines (Blood Moon, Lattice + Ouphe) do not kill: they ride along, and the matchup decides
    # whether they stop the other deck (`locks.plan_lock`).
    top = list(lines[:TOP_LINES]) + [line for line in lock_lines(search, compiled) if line.curve[-1] > 0]
    odds = UnionOdds(search, top, samples=samples)
    lethal = [line_lethal(search, line, odds.clock.threats[i]) for i, line in enumerate(top)]
    return Side(key, search, top, main_deck(compiled), odds,
                [plan(line, search.deck, i, lethal[i - 1]) for i, line in enumerate(top, start=1)])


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
                ready = sources.castable(turn)
                p_event = ready.probability(size, seen_cards(turn, victim.search.on_the_play)) \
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
                        extra = ready.burst - (0 if answer.once else 1)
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


def _drops(base: Sequence[float], early: Sequence[float]) -> list[float]:
    """Points of P(plan online by T) lost, per early turn."""
    return [round(max(0.0, b - e), 4) for b, e in zip(base, early, strict=True)]


def score(row: Mapping[str, Any]) -> float:
    """What sorts the Cards tab: the early plan its copies carry plus the most it removes from the opponent."""
    return float(max(row["dropEarly"], default=0.0) + max(row["cutValue"], max(row.get("cutEarly") or [0.0])))


def _sort(rows: list[dict[str, Any]]) -> None:
    rows.sort(key=lambda r: (-score(r), -r["turnShift"], r["card"]))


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
    horizon = them.odds.horizon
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
                results.append(tax_value(replay, taxes[0], copies, size, mine=me, card=name))
            if counters:
                results.append(counter_value(replay, counters[0], int(profile.get("counterTax") or 0), ready))
            spare = spare_drop(me, name, SPARE_TURN) if use.land else None
            if spare is not None and results:
                results[-1].text += (f"; extra land drops leave room for it by my turn {SPARE_TURN} without"
                                     f" costing the plan its land drop: {round(spare * 100)}%")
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
    before, after = victim.odds.lethal_turns, victim.odds.lethal_of(every - set(weights))
    removed = 0.0
    for row, u0, u1 in zip(victim.odds.turns, before, after, strict=True):
        if u0 is None or u1 is not None:
            continue  # not dead by the horizon, or the rest of their clock still kills by then
        # In time: usable by the turn the first cut line comes online.
        online = min((t for t in (row[i] for i in weights) if t is not None), default=u0)
        w = 1.0 if ready is None else ready[min(online, len(ready)) - 1]
        removed += w * reliable
    return round(removed / len(before), 4) if before else 0.0


def timed_early(victim: Side, cuts: Sequence[Cut], ready: Sequence[float] | None) -> list[float]:
    """Per early turn T, points of the victim's P(plan online by T) the cuts answer in time: the samples whose
    plan is online by T only through cut lines, counted when the answer is usable by the turn the first cut
    line comes (`ready`; None: always), times how reliable the cuts are."""
    if not cuts or not victim.lines or not victim.odds.orders:
        return [0.0] * len(EARLY_TURNS)
    weights: dict[int, float] = {}
    for cut in cuts:
        weights[cut.line] = max(weights.get(cut.line, 0.0), cut.weight)
    mass = {i: victim.plans[i]["curve"][-1] for i in weights}
    total = sum(mass.values())
    reliable = sum(weights[i] * mass[i] for i in weights) / total if total else 0.0
    out = [0.0] * len(EARLY_TURNS)
    for row in victim.odds.turns:
        cut_turn = min((t for i, t in enumerate(row) if i in weights and t is not None), default=None)
        if cut_turn is None:
            continue
        rest = min((t for i, t in enumerate(row) if i not in weights and t is not None), default=None)
        w = 1.0 if ready is None else ready[min(cut_turn, len(ready)) - 1]
        for k, turn in enumerate(EARLY_TURNS):
            if cut_turn <= turn and (rest is None or rest > turn):
                out[k] += w * reliable
    n = len(victim.odds.turns)
    return [round(v / n, 4) for v in out]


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
    """Per card: `dropEarly` (points of P(its plan online by T) lost if its copies were blanks, for T in
    `EARLY_TURNS`, on the shared shuffles), `turnShift` (how much later the mean lethal turn comes without them),
    `cutValue` (the opponent's win chance it removes) and `cutEarly` (their early plan it answers in time)."""
    answers = answers or {}
    early = me.odds.early(me.odds.online)
    last = len(EARLY_TURNS) - 1
    slot_rows: list[dict[str, Any]] = []
    slot_drop: dict[str, tuple[tuple[str, ...], list[float]]] = {}
    for cards in slots(me):
        drops = _drops(early, me.odds.early(me.odds.blank(set(cards))[1]))
        slot_rows.append({"cards": list(cards), "dropEarly": drops,
                          "lines": [p["id"] for p in me.plans if set(cards) <= set(p["cards"])]})
        for card in cards:
            if card not in slot_drop or max(drops) > max(slot_drop[card][1]):
                slot_drop[card] = (cards, drops)
    rows: list[dict[str, Any]] = []
    # Pitch odds are shown by the turn their fastest line usually comes.
    pitch_turn = min((p["typicalTurn"] for p in them.plans if p["typicalTurn"]), default=2)
    by = EARLY_TURNS[last]
    for name, copies in me.search.deck.copies.items():
        turns, online = me.odds.blank({name})
        drops = _drops(early, me.odds.early(online))
        top = max(drops)
        # How far its copies move the lethal turn (a miss counted as the turn after the horizon).
        shift = round(mean_turn(turns, me.odds.horizon) - mean_turn(me.odds.lethal_turns, me.odds.horizon), 2)
        in_lines = [p for p in me.plans if name in p["cards"]]
        answer = answers.get(name)
        mine = [c for c in my_cuts if c.card == name and not superseded(c, answers)]
        ready = answer.ready if answer else None
        cut_points = timed_removed(them, mine, ready)
        in_time = cut_points
        late_note = None
        if mine and answer is not None:
            # Held but not yet castable: the timing note is about mana and routes, not about drawing it.
            held = [at_least(copies, me.search.deck.size, mine_seen(t)) for t in range(1, them.odds.horizon + 1)]
            anytime = timed_removed(them, mine, held)
            land = bool(((me.search.cards.get(name) or {}).get("profile") or {}).get("isLand"))
            if anytime >= TINY and cut_points < anytime / 2:
                spans = sorted({them.plans[c.line]["typicalTurn"] or them.search.horizon for c in mine})
                span = f"T{spans[0]}" + (f"–T{spans[-1]}" if spans[-1] != spans[0] else "")
                ready_turn = first_ready(answer.ready)
                when = f"ready by T{ready_turn}" if ready_turn else f"rarely ready by T{them.odds.horizon}"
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
                if value.get("dropEarly"):
                    value["dropEarly"] = [round(v * factor, 4) for v in value["dropEarly"]]
        cut_points = round(cut_points * factor, 4)
        removal_early = [round(v * factor, 4) for v in timed_early(them, mine, ready)]
        interactions = ([{"kind": "removal", "value": cut_points, "dropEarly": removal_early, "text": ""}] if mine else []) \
            + values
        cut_points = round(cut_points + sum(v["value"] for v in values), 4)
        cut_early = [round(min(1.0, sum((i.get("dropEarly") or [0.0] * len(EARLY_TURNS))[k] for i in interactions)), 4)
                     for k in range(len(EARLY_TURNS))]
        cut = max(cut_points, max(cut_early))
        exposed = sorted({c.card for c in their_cuts if c.target.card == name})
        reasons: list[str] = []
        good = top >= GOOD or cut >= GOOD
        turns_text = f"{shift:g} turn{'s' if shift != 1 else ''}"
        if top >= GOOD:
            reasons.append(f"carries lines {', '.join('#' + str(p['rank']) for p in in_lines)}" if in_lines
                           else "mana for the lines")
            peak = drops.index(top)
            reasons.append(f"without it the plan is online by T{EARLY_TURNS[peak]} {_pts(top)}"
                           + (f" and the lethal turn comes {turns_text} later on average" if shift >= 0.05 else ""))
        clocks_only = bool(in_lines) and all(p.get("kind") == "clock" for p in in_lines)
        if clocks_only and top < GOOD:
            reasons.append(f"only adds a clock: moves the lethal turn by {turns_text}")
        elif in_lines and top < GOOD and shift >= LATE:
            reasons.append(f"matters late: barely moves the plan by T{by}, but the lethal turn comes {turns_text} later without it")
        if mine:
            names = sorted({c.target.name for c in mine})
            targets = names[:3] + ([f"{len(names) - 3} more"] if len(names) > 3 else [])
            verbs = sorted({VERB[c.answer.effect] for c in mine})
            piece_copies = sum({c.target.card: them.search.deck.copies.get(c.target.card, 0) for c in mine}.values())
            early_peak = removal_early.index(max(removal_early))
            only = " only" if max(in_time, removal_early[early_peak]) < GOOD else ""
            reasons.append(f"{'/'.join(verbs)} {', '.join(targets)} ({piece_copies} cop{'y' if piece_copies == 1 else 'ies'})"
                           f"{only}: {_pts(removal_early[early_peak])} of their plan by T{EARLY_TURNS[early_peak]}"
                           f" and {_pts(in_time)} of their"
                           f" win chance by T{them.odds.horizon}, in time")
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
        if in_lines and top < TINY and name in slot_drop:
            cards, slot = slot_drop[name]
            others = [c for c in cards if c != name]
            reasons.append(f"redundant with {', '.join(others)}; without all of them {_pts(max(slot))} of the plan"
                           f" by T{EARLY_TURNS[slot.index(max(slot))]}")
        for why in list(misses.get(name, []))[:2]:
            if not mine or why not in reasons:
                reasons.append(why)
        if any(a.opponent_events for a in answers_of(me.cards.get(name, {"name": name}))) and not any(c.weight < 1 for c in mine):
            reasons.append(sources.text())
        reasons += [f"⚠ {text}" for text in anti.get(name, [])]
        if exposed:
            reasons.append("⚠ cut by " + ", ".join(exposed))
        land_answer = answer is not None and bool(((me.search.cards.get(name) or {}).get("profile") or {}).get("isLand"))
        if good:
            tone = "good"
        elif land_answer and not anti.get(name):
            tone = "neutral"  # a land first: a mana source with an option, not a bad removal
        elif (not in_lines or top < TINY) and top < GOOD / 2 and cut < GOOD / 2 and shift < LATE:
            tone = "bad"
            if not reasons or all(r.startswith("⚠") or r in misses.get(name, []) or r == sources.text() for r in reasons):
                reasons.insert(0, f"moves neither the plan by T{by} nor the lethal turn"
                               + (" and cuts nothing" if misses.get(name) else ""))
        elif anti.get(name):
            tone = "bad"
        else:
            tone = "neutral"
        rows.append({"card": name, "copies": copies, "dropEarly": drops, "turnShift": shift,
                     "cutValue": cut_points, "cutEarly": cut_early,
                     "lines": [p["id"] for p in in_lines], "cuts": sorted({them.plans[c.line]["id"] for c in mine}),
                     "cutBy": exposed, "tone": tone, "reason": "; ".join(reasons),
                     "interactions": interactions,
                     "exchange": trade and {"cards": round(trade.cards, 2), "mana": round(trade.mana, 2),
                                            "against": trade.against}})
    _sort(rows)
    slot_rows.sort(key=lambda r: -max(r["dropEarly"]))
    return rows, slot_rows


# -- the report ----------------------------------------------------------------------------------------


@dataclass
class Opposed:
    """One side attacking the other: its lethal turns with the defender's blockers, removal, counters and
    taxes, and the turns the defender's locks or uninteractable engines win instead."""

    turns: list[int | None]
    """Per sample, the turn the attacker kills (None: not by the horizon)."""
    lost: list[int | None]
    """Per sample, the turn a lock or engine of the defender wins against the attacker (None: never)."""
    locks: list[dict[str, Any]]
    answers: dict[str, float]
    """My answer card -> points of the defender's lock wins it prevents."""


def removals_from(cuts: Sequence[Cut], actor: Side, victim: Side, answers: Mapping[str, Answering]) -> list[Removal]:
    """The actor's cuts on the victim's lines as removal in combat: per card, the goals it can hit."""
    by_card: dict[str, Removal] = {}
    for cut in cuts:
        line = victim.lines[cut.line]
        if line.family == "lock" or cut.answer.effect == "discard":  # discard is no removal in combat
            continue
        goals = frozenset({*line.goal, cut.target.card, cut.target.name})
        answer = answers.get(cut.card)
        ready = (first_ready(answer.ready) if answer is not None else None) or 1
        seen = by_card.get(cut.card)
        if seen is None:
            by_card[cut.card] = Removal(cut.card, cut.answer.effect, goals, cut.weight, ready)
        else:
            seen.goals = seen.goals | goals
            seen.weight = max(seen.weight, cut.weight)
    return list(by_card.values())


def _first_seen(order: Sequence[str], cards: set[str], play: bool, horizon: int) -> int | None:
    for turn in range(1, horizon + 1):
        if any(c in cards for c in order[:seen_cards(turn, play)]):
            return turn
    return None


def opposed(me: Side, them: Side, their_cuts: Sequence[Cut], my_cuts: Sequence[Cut],
            their_answers: Mapping[str, Answering], my_answers: Mapping[str, Answering]) -> Opposed:
    """My clock against their defense, and their locks and engines against my plan."""
    removals = removals_from(their_cuts, them, me, their_answers)
    taxes = [(name, tax.where) for name, card in them.cards.items() for tax in taxes_of(card)[:1]]
    plans: list[LockPlan] = [p for i, line in enumerate(them.lines) if line.family == "lock"
                             for p in [plan_lock(me, them, i)] if p is not None]
    engines = engine_lines(them)
    engine_answers = {e: {c.card for c in my_cuts if c.line == e} for e in engines}
    play = me.search.on_the_play
    horizon = me.odds.horizon
    clock = me.odds.clock
    turns: list[int | None] = []
    lost: list[int | None] = []
    lock_stats = {p.index: {"assembled": 0, "won": 0, "answered": 0} for p in plans}
    answer_value: dict[str, float] = defaultdict(float)
    for o, (row, order) in enumerate(zip(me.odds.turns, me.odds.orders, strict=True)):
        theirs = them.odds.turns[o] if o < len(them.odds.turns) else [None] * len(them.lines)
        their_order = them.odds.orders[o] if o < len(them.odds.orders) else []
        defense = defense_for(clock, them.odds.clock, theirs, their_order, removals, taxes, seed=o)
        outcome = clock.lethal(row, order, defense=defense)
        mine, win = outcome.turn, None
        active = [(t, p) for p in plans for t in [theirs[p.index]] if t is not None]
        if active:
            k, plan = min(active, key=lambda a: a[0])
            start = k + 1 if play else k

            mine, answered = _under_lock(clock, plan, row, order, defense, start, None)
            stats = lock_stats[plan.index]
            stats["assembled"] += 1
            stats["answered"] += int(answered)
            if mine is None:
                win = k
                stats["won"] += 1
            else:
                for card, _, _ in plan.answers:
                    if _under_lock(clock, plan, row, order, defense, start, card)[0] is None:
                        answer_value[card] += 1
        for e in engines:
            t = theirs[e] if e < len(theirs) else None
            if t is None:
                continue
            mine_by = t if play else t - 1
            seen = _first_seen(order, engine_answers[e], play, horizon) if engine_answers[e] else None
            if (seen is None or seen > mine_by) and (mine is None or mine > t):
                win = t if win is None else min(win, t)
                mine = None if mine is not None and mine > t else mine
        turns.append(mine)
        lost.append(win)
    n = max(1, len(me.odds.orders))
    reports = [_lock_report(p, them, lock_stats[p.index], n) for p in plans]
    for e in engines:
        line = them.plans[e]
        wins = sum(1 for o, w in enumerate(lost) if w is not None and them.odds.turns[o][e] == w)
        if wins:
            answers = sorted(engine_answers[e])
            reports.append({"line": line["id"], "label": line["label"], "kind": "engine", "assembled": None,
                            "wins": round(wins / n, 4), "outs": None, "outLines": [],
                            "text": f"{line['label']}: free casting engine — "
                                    + (f"your answers in time: {', '.join(answers)}" if answers
                                       else "you have no answer to it in time") + f"; wins {round(100 * wins / n)}% of games"})
    return Opposed(turns, lost, reports, {c: round(v / n, 4) for c, v in answer_value.items()})


def _under_lock(clock: Clock, plan: LockPlan, row: Sequence[int | None], order: Sequence[str], defense: Any,
                start: int, exclude: str | None) -> tuple[int | None, bool]:
    """My lethal turn with their lock from my turn `start` until one of my answer lines breaks it (my
    deployed creatures keep attacking; new threats come from the lines searched under the lock)."""
    from .lethal import Phase

    horizon = clock.horizon
    breaks = [plan.clock.first(model, order, horizon) for card, model, _ in plan.answers if card != exclude]
    b = min((t for t in breaks if t is not None), default=None)
    phases = [Phase(1, clock.threats, row)]
    if b is None or b > start:
        phases.append(Phase(start, plan.clock.threats, plan.clock.row(order)))
        if b is not None:
            phases.append(Phase(b, clock.threats, row))
    return clock.lethal(row, order, defense=defense, phases=phases).turn, b is not None and b <= horizon


def _lock_report(plan: LockPlan, them: Side, stats: Mapping[str, int], n: int) -> dict[str, Any]:
    line = them.plans[plan.index]
    assembled = stats["assembled"] / n
    outs = 1 - stats["won"] / stats["assembled"] if stats["assembled"] else None
    names = sorted({card for card, _, _ in plan.answers}
                   | {g for ln in plan.lines for g in ln.goal})
    if outs is None:
        out_text = "never assembled here"
    else:
        listed = ", ".join(names[:4]) + ("…" if len(names) > 4 else "")
        out_text = (f"outs: {listed}{' only' if len(names) <= 2 else ''}" if names else "no out once it is in play")
        out_text += (f" — you still kill by T{LETHAL_HORIZON} in {round(100 * outs)}% of the games it lands"
                     " (threats already in play count)")
    return {
        "line": line["id"], "label": plan.label, "kind": "lock", "effects": plan.locked.words,
        "assembled": round(assembled, 4), "wins": round(stats["won"] / n, 4),
        "outs": None if outs is None else round(outs, 4), "hurt": plan.hurt,
        "outLines": plan.out_lines,
        "text": f"{plan.label}: {'; '.join(plan.locked.words) or 'your plan stops'} — {out_text}",
    }


def advantages(side: Side) -> list[dict[str, Any]]:
    """What the side gets ahead in without winning yet: clocks installed, cards, mana."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line, plan_ in zip(side.lines, side.plans, strict=True):
        threat = side.odds.clock.threats[side.lines.index(line)]
        kind = threat.kind
        if kind not in {"clock", "advantage"} or threat.goal in seen:
            continue
        seen.add(threat.goal)
        turn = plan_["typicalTurn"]
        p = plan_["curve"][-1]
        if kind == "clock":
            text = f"clock installed T{turn}: {threat.text(turn)}" if turn else f"clock: {threat.text()}"
            out.append({"kind": "clock", "line": plan_["id"], "turn": turn, "p": p, "text": text})
        else:
            out.append({"kind": "cards", "line": plan_["id"], "turn": turn, "p": p,
                        "text": f"card advantage T{turn}: {threat.text()}"})
    deck = side.search.deck
    fast = sorted(n for n in deck.copies if len(deck.lands.get(n, ())) > 1 or n in deck.oneshot or n in deck.rituals)
    if fast:
        copies = sum(deck.copies[n] for n in fast)
        p = at_least_one(copies, deck.size, seen_cards(1, side.search.on_the_play))
        out.append({"kind": "mana", "line": None, "turn": 1, "p": round(p, 4),
                    "text": f"mana advantage: {', '.join(fast[:4])}{'…' if len(fast) > 4 else ''}"
                            f" ({copies} copies) — one in the opening hand {round(100 * p)}%"})
    out.sort(key=lambda a: (a["kind"] != "clock", a["turn"] or 99))
    return out


def verdict(side: Side, cuts_by: Sequence[Cut], cuts_on: Sequence[Cut], victim: Side,
            attack: Opposed | None = None, defend: Opposed | None = None) -> dict[str, Any]:
    """`attack`: this side's clock against the victim's defense, with the victim's locks and engines this side
    faces (`locks`); `defend`: the victim's attack, whose `lost` turns are this side's lock or engine wins."""
    goldfish = side.odds.base
    turns = list(attack.turns) if attack else list(side.odds.lethal_turns)
    if defend is not None:
        turns = [min((t for t in (a, w) if t is not None), default=None) for a, w in zip(turns, defend.lost, strict=True)]
    real = lethal_curve(turns, side.odds.horizon)
    lethal = [p.get("lethal") or {} for p in side.plans]
    best_i = max(range(len(side.plans)), key=lambda i: (lethal[i].get("curve") or [0])[-1], default=-1)
    best = side.plans[best_i] if best_i >= 0 else None
    points, share = removed_share(victim, cuts_by)
    exposed_points, exposed_share = removed_share(side, cuts_on)
    return {
        "speed": first_at(real, 0.5), "lethalCurve": real, "consistency": real[-1] if real else 0.0,
        "goldfish": {"speed": first_at(goldfish, 0.5), "curve": goldfish, "method": "monteCarlo"},
        "deploy": {"speed": first_at(side.odds.deploy, 0.5), "curve": side.odds.deploy},
        "bestLine": best and {"id": best["id"], "label": best["label"], "kind": best.get("kind"),
                              "p": (lethal[best_i].get("curve") or [0.0])[-1], "turn50": lethal[best_i].get("turn50"),
                              "text": lethal[best_i].get("text", "")},
        "advantages": advantages(side),
        "locks": attack.locks if attack is not None else [],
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
    cards, slot_rows, answers = {}, {}, {}
    for actor, victim in ((me, them), (them, me)):
        answers[actor.key] = answering(actor, victim)
        cards[actor.key], slot_rows[actor.key] = card_values(
            actor, victim, cuts[actor.key], cuts[victim.key], misses[actor.key], sources[actor.key],
            anti[actor.key], turns[actor.key], answers[actor.key])
    attacks = {actor.key: opposed(actor, victim, cuts[victim.key], cuts[actor.key], answers[victim.key], answers[actor.key])
               for actor, victim in ((me, them), (them, me))}
    for actor, victim in ((me, them), (them, me)):
        _lock_values(cards, actor, victim, attacks[victim.key])
    against: dict[str, list[dict[str, Any]]] = {}
    overall: dict[str, dict[str, Any]] = {}
    for actor, victim in ((me, them), (them, me)):
        models = [LineCuts(actor, victim, i, answers[actor.key]) for i in range(len(victim.plans))]
        against[victim.key] = [versus(actor, victim, i, answers[actor.key], model=m) for i, m in enumerate(models)]
        blind = [{"card": name, "reason": reason} for name, card in sorted(actor.cards.items()) for reason in unread(card)]
        overall[victim.key] = {**summary(victim, models), "unread": blind}
    return {
        "onThePlay": me.search.on_the_play,
        "horizon": me.odds.horizon,
        "earlyTurns": list(EARLY_TURNS),
        "deployHorizon": me.search.horizon,
        "verdict": {s.key: verdict(s, cuts[s.key], cuts[other(s.key)], sides[other(s.key)], attacks[s.key],
                                   attacks[other(s.key)]) for s in (me, them)},
        "plans": {s.key: [{**p, "versus": v} for p, v in zip(s.plans, against[s.key], strict=True)] for s in (me, them)},
        "cards": cards,
        "slots": slot_rows,
        "cuts": [*cut_rows(cuts["me"], me, them, turns["me"]), *cut_rows(cuts["opponent"], them, me, turns["opponent"])],
        "versus": overall,
        "samples": len(me.odds.orders),
    }


def _lock_values(cards: dict[str, list[dict[str, Any]]], side: Side, victim: Side, attack: Opposed) -> None:
    """`side`'s locks and engines against `victim` (`attack`: the victim attacking): their pieces are the cards
    that hurt most; the victim's answers to them are worth the lock wins they prevent."""
    for lock in attack.locks:
        if not lock["wins"]:
            continue
        line = next((ln for ln, p in zip(side.lines, side.plans, strict=True) if p["id"] == lock["line"]), None)
        pieces = {c for g in line.groups for c in g.cards()} if line is not None else set()
        for row in cards[side.key]:
            if row["card"] in pieces:
                value = lock["wins"]
                row["interactions"] = [*(row.get("interactions") or []),
                                       {"kind": "lock", "value": value, "dropEarly": None, "text": lock["text"]}]
                row["cutValue"] = round(row["cutValue"] + value, 4)
                row["tone"] = "good"
                row["reason"] = f"lock piece — {lock['text']}; wins {round(100 * value)}% of games" + (
                    f"; {row['reason']}" if row["reason"] else "")
    for card, value in attack.answers.items():
        for row in cards[victim.key]:
            if row["card"] == card and value > 0:
                row["interactions"] = [*(row.get("interactions") or []),
                                       {"kind": "lock", "value": value, "dropEarly": None, "text": "breaks their lock"}]
                row["cutValue"] = round(row["cutValue"] + value, 4)
                row["reason"] = f"out to their lock: breaks it in {round(100 * value)}% of games" + (
                    f"; {row['reason']}" if row["reason"] else "")
                if row["cutValue"] >= GOOD:
                    row["tone"] = "good"
    for rows in cards.values():
        _sort(rows)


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
