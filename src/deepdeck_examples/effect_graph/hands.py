"""Which opening hands to keep: P(the opponent is dead by turn T | these seven cards).

- `HandEvaluator.evaluate(hand)`: per line, P(this line alone has killed by T | hand), exact (its online
  curve given the hand, shifted by its lethal offset, `lethal.alone_curve`); for the deck, the cumulative
  clock (`lethal.Clock`: every line's threat adding its damage) played out on sampled library orders
  completing the hand (Monte Carlo, labelled). Deploying a threat is a clock installed, not a win.
- `hand_profiles`: the smallest piece sets that make a line lethal early (keep), the hands that have no
  line (mulligan), against a baseline: a random seven and a London mulligan to six, sampled.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from .lethal import LETHAL_HORIZON, Clock, alone_curve
from .line_odds import SEED

if TYPE_CHECKING:
    from .lines import FoundLine, LineSearch

HAND = 7
BASELINE_SAMPLES = 1500
HAND_SAMPLES = 1500
KEEP_PROFILES = 4


class HandEvaluator:
    def __init__(self, search: LineSearch, lines: Sequence[FoundLine], *, samples: int = HAND_SAMPLES,
                 horizon: int = LETHAL_HORIZON) -> None:
        self.search = search
        self.lines = list(lines)
        self.deck = search.deck
        self.horizon = horizon
        self.on_the_play = search.on_the_play
        self.samples = samples
        self.clock = Clock(search, self.lines, horizon=horizon)
        self.conditions = self.clock.conditions
        self.pieces = {card for line in self.lines for g in line.groups for card in g.cards()}

    def evaluate(self, hand: Sequence[str]) -> dict[str, Any]:
        known = Counter(hand)
        problems = [f"{name}: {n} in hand, {self.deck.copies.get(name, 0)} in the deck"
                    for name, n in known.items() if n > self.deck.copies.get(name, 0)]
        if problems:
            raise ValueError("Impossible hand: " + "; ".join(problems))
        per_line = [alone_curve(self.search, line, self.clock.threats[i], self.horizon, known=known)
                    for i, line in enumerate(self.lines)]
        return {"hand": list(hand), "curve": self._union_monte_carlo(known), "method": "monteCarlo",
                "lines": per_line, "lineMethod": "exact"}

    def _union_monte_carlo(self, known: Counter[str]) -> list[float]:
        fixed = list(known.elements())
        library = [n for n, k in self.deck.copies.items() for _ in range(k - known[n])]
        rng = random.Random(SEED)
        hits = [0] * self.horizon
        for _ in range(self.samples):
            rng.shuffle(library)
            turn = self.first_turn(fixed + library, len(fixed) or HAND)
            if turn is not None:
                for t in range(turn - 1, self.horizon):
                    hits[t] += 1
        return [round(h / self.samples, 4) for h in hits]

    def first_turn(self, order: Sequence[str], hand_size: int = HAND, skip: int | None = None) -> int | None:
        """The turn the opponent is dead for this library order (`skip`: a card bottomed by a mulligan)."""
        cards = [c for i, c in enumerate(order) if i != skip]
        hand = hand_size if skip is None else hand_size - 1
        row = self.clock.row(cards, hand)
        return self.clock.lethal(row, cards, hand_size=hand).turn

    # -- baseline and profiles ------------------------------------------------------------

    def baseline(self, samples: int = BASELINE_SAMPLES) -> dict[str, Any]:
        """P(opponent dead by T) for a random seven and after a London mulligan to six (sampled)."""
        library = [n for n, k in self.deck.copies.items() for _ in range(k)]
        rng = random.Random(SEED + 1)
        seven = [0] * self.horizon
        six = [0] * self.horizon
        for _ in range(samples):
            rng.shuffle(library)
            for hits, skip in ((seven, None), (six, self.bottom(library[:HAND]))):
                turn = self.first_turn(library, HAND, skip)
                if turn is not None:
                    for t in range(turn - 1, self.horizon):
                        hits[t] += 1
        return {"random7": [round(h / samples, 4) for h in seven], "mulligan6": [round(h / samples, 4) for h in six],
                "method": "monteCarlo", "samples": samples}

    def bottom(self, hand: Sequence[str]) -> int:
        """London mulligan: bottom a card no line uses (an extra land first when there are four or more)."""
        lands = [i for i, c in enumerate(hand) if c in self.deck.lands]
        spare = [i for i, c in enumerate(hand) if c not in self.pieces]
        spare_lands = [i for i in spare if i in lands]
        if len(lands) >= 4 and spare_lands:
            return spare_lands[-1]
        spare_spells = [i for i in spare if i not in lands]
        return (spare_spells or spare or [len(hand) - 1])[-1]


def _representatives(line: FoundLine, deck: Any) -> list[str]:
    cards = []
    for group in line.groups:
        cards.append(max(group.cards(), key=lambda c: (deck.copies.get(c, 0), c)))
    return cards


def _land_for(line: FoundLine, deck: Any) -> str | None:
    model = line.model
    colors = {c for g in line.groups for a in g.alternatives for c, _ in a.cost[1]}
    names = [n for cls in model.classes if cls.land is not None and not cls.piece
             and (not colors or any(set(u) & colors for u in cls.land)) for n in cls.cards]
    names = names or [n for n in deck.lands if n not in {c for g in line.groups for c in g.cards()}]
    return max(names, key=lambda n: (n not in deck.tapped, deck.copies[n], n), default=None)


def keep_profile(evaluator: HandEvaluator, index: int) -> dict[str, Any] | None:
    from .lines import line_label, percent

    line = evaluator.lines[index]
    deck = evaluator.deck
    pieces = _representatives(line, deck)
    land = _land_for(line, deck)
    best: tuple[tuple[int, float], int, list[float]] | None = None
    for k in range(0, 4):
        known = Counter(pieces)
        if land and k:
            known[land] += k
        if any(n > deck.copies.get(c, 0) for c, n in known.items()) or sum(known.values()) > HAND:
            break
        curve = alone_curve(evaluator.search, line, evaluator.clock.threats[index], evaluator.horizon, known=known)
        turn = next((t for t, p in enumerate(curve, start=1) if p >= 0.5), evaluator.horizon + 1)
        rank = (turn, -round(curve[-1], 2))
        if best is None or rank < best[0]:
            best = (rank, k, curve)
    if best is None:
        return None
    (turn, _), k, curve = best
    cards = ([f"{land} ×{k}"] if land and k else []) + pieces
    if turn <= evaluator.horizon:
        outcome = f"lethal on turn {turn} alone, {percent(curve[turn - 1])}"
    else:
        outcome = f"lethal alone {percent(curve[-1])} by turn {evaluator.horizon}"
    return {"line": line_label(line), "kind": evaluator.clock.threats[index].kind, "cards": cards, "lands": k, "curve": curve,
            "turn": turn if turn <= evaluator.horizon else None, "text": " + ".join(cards) + f" → {outcome}"}


def _filler(evaluator: HandEvaluator, avoid: set[str], lands: bool) -> list[str]:
    deck = evaluator.deck
    fast = set(deck.oneshot) | deck.rituals
    pool = [n for n in deck.copies if n not in avoid and n not in fast and (n in deck.lands) == lands]
    pool.sort(key=lambda n: (-deck.copies[n], n))
    return [n for n in pool for _ in range(deck.copies[n])]


def hand_profiles(search: LineSearch, lines: Sequence[FoundLine]) -> dict[str, Any]:
    from .lines import percent

    if not lines:
        return {"keep": [], "mulligan": [], "baseline": None}
    evaluator = HandEvaluator(search, lines[:8])
    keep = []
    for i in range(min(KEEP_PROFILES, len(evaluator.lines))):
        profile = keep_profile(evaluator, i)
        if profile:
            keep.append(profile)
    baseline = evaluator.baseline()
    target = baseline["mulligan6"][-1]
    mulligan = []
    spells = _filler(evaluator, evaluator.pieces, lands=False)
    lands = _filler(evaluator, evaluator.pieces, lands=True)
    best = _representatives(evaluator.lines[0], evaluator.deck)
    candidates = [("No line piece, three lands", lands[:3] + spells[:4])]
    if not any(c in evaluator.deck.lands for c in best):
        candidates.append(("The best line's pieces, no land", best + spells[:HAND - len(best)]))
    candidates.append(("One land, no piece", lands[:1] + spells[:6]))
    for label, hand in candidates:
        if len(hand) != HAND:
            continue
        result = evaluator.evaluate(hand)
        p = result["curve"][-1]
        mulligan.append({"label": label, "hand": hand, "curve": result["curve"], "method": result["method"],
                         "verdict": "keep" if p >= target else "mulligan",
                         "text": f"{label}: lethal {percent(p)} by turn {evaluator.horizon}"
                                 f" (mulligan to 6: {percent(target)})"})
    return {"keep": keep, "mulligan": mulligan, "baseline": baseline, "horizon": evaluator.horizon}


def verdict(curve: Sequence[float], baseline: Mapping[str, Any]) -> str:
    return "keep" if curve[-1] >= baseline["mulligan6"][-1] else "mulligan"
