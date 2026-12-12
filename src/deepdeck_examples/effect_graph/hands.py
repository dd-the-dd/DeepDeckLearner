"""Which opening hands to keep: the lines, conditioned on a hand.

- `HandEvaluator.evaluate(hand)`: P(at least one line by turn T | these seven
  cards), from the remaining library. With seven known cards only a few draws
  remain, so the union over lines is exact: every multiset of draws is
  enumerated over "union classes" (cards no line tells apart are merged), and
  the last draw is weighted by exchangeability for lines with a setup turn.
  A line with a land-name condition makes the union a seeded Monte Carlo.
- `hand_profiles`: the smallest piece sets that make a line likely (keep), the
  hands that have no line (mulligan), against a baseline: a random seven and
  a London mulligan to six, sampled.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from math import comb
from typing import TYPE_CHECKING, Any

from .line_odds import SEED, LineModel, exact_curve, seen_cards
from .line_sim import ConditionLine

if TYPE_CHECKING:
    from .lines import FoundLine, LineSearch

HAND = 7
BASELINE_SAMPLES = 1500
HAND_SAMPLES = 1500
KEEP_PROFILES = 4


class HandEvaluator:
    def __init__(self, search: LineSearch, lines: Sequence[FoundLine], *, samples: int = HAND_SAMPLES) -> None:
        self.search = search
        self.lines = list(lines)
        self.deck = search.deck
        self.horizon = search.horizon
        self.on_the_play = search.on_the_play
        self.samples = samples
        self.conditions = {
            i: ConditionLine(search.graph, search.side, self.deck, line.groups, line.condition, line.goal[0])
            for i, line in enumerate(self.lines) if line.condition
        }
        keys: dict[tuple[int, ...], list[str]] = defaultdict(list)
        for name in self.deck.copies:
            keys[tuple(line.model.class_of.get(name, -1) for line in self.lines)].append(name)
        self.union = [(key, names) for key, names in keys.items() if any(k >= 0 for k in key)]
        self.pieces = {card for line in self.lines for g in line.groups for card in g.cards()}
        # A line online some turns after it is possible (stun counters) reads the cards seen by that earlier
        # turn: the exact union over one draw vector cannot, the sampled one does.
        self.delayed = any(line.model.delay for line in self.lines)

    # -- one line or the union ---------------------------------------------------------------

    def _possible(self, index: int, turn: int, prev: Mapping[str, int], new: Mapping[str, int]) -> bool:
        model: LineModel = self.lines[index].model
        return model.possible(turn, model.capped(model.counts_of(prev)), model.capped(model.counts_of(new)))

    def evaluate(self, hand: Sequence[str]) -> dict[str, Any]:
        known = Counter(hand)
        problems = [f"{name} : {n} exemplaire(s) en main, {self.deck.copies.get(name, 0)} dans le deck"
                    for name, n in known.items() if n > self.deck.copies.get(name, 0)]
        if problems:
            raise ValueError("Main impossible : " + " ; ".join(problems))
        per_line = []
        for i, line in enumerate(self.lines):
            if i in self.conditions:
                curve = self.conditions[i].curve(horizon=self.horizon, on_the_play=self.on_the_play,
                                                 samples=self.samples, known=known)
            else:
                curve = exact_curve(line.model, self.horizon, on_the_play=self.on_the_play, known=known)
            per_line.append(curve)
        if self.conditions or len(hand) < HAND or self.delayed:
            union, method = self._union_monte_carlo(known), "monteCarlo"
        else:
            union, method = self._union_exact(known), "exact"
        return {"hand": list(hand), "curve": union, "method": method, "lines": per_line}

    def _union_exact(self, known: Counter[str]) -> list[float]:
        library = self.deck.size - sum(known.values())
        remaining = [(key, names, sum(self.deck.copies[n] - known[n] for n in names)) for key, names in self.union]
        other = library - sum(r for _, _, r in remaining)
        draws = [seen_cards(t, self.on_the_play) - HAND for t in range(1, self.horizon + 1)]
        top = max(draws)
        states: dict[tuple[int, tuple[int, ...]], float] = {(0, ()): 1.0}
        for _, _, copies in remaining:
            nxt: dict[tuple[int, tuple[int, ...]], float] = defaultdict(float)
            for (drawn, vec), w in states.items():
                for a in range(min(copies, top - drawn) + 1):
                    nxt[(drawn + a, (*vec, a))] += w * comb(copies, a)
            states = nxt
        representative = [names[0] for _, names, _ in remaining]
        curve = []
        for turn, n in enumerate(draws, start=1):
            total = comb(library, n)
            p = 0.0
            for (drawn, vec), w in states.items():
                if not 0 <= n - drawn <= other:
                    continue
                weight = w * comb(other, n - drawn) / total
                new = known + Counter({representative[j]: a for j, a in enumerate(vec) if a})
                lasts: list[tuple[float, Counter[str]]] = [(1.0, new)] if n == 0 else []
                if n:
                    if n - drawn:
                        lasts.append(((n - drawn) / n, new))
                    for j, a in enumerate(vec):
                        if a:
                            lasts.append((a / n, new - Counter({representative[j]: 1})))
                for share, prev in lasts:
                    if any(self._possible(i, turn, prev, new) for i in range(len(self.lines))):
                        p += weight * share
            curve.append(round(min(1.0, p), 4))
        return curve

    def _union_monte_carlo(self, known: Counter[str]) -> list[float]:
        fixed = list(known.elements())
        library = [n for n, k in self.deck.copies.items() for _ in range(k - known[n])]
        rng = random.Random(SEED)
        hits = [0] * self.horizon
        for _ in range(self.samples):
            rng.shuffle(library)
            turn = self.first_turn(fixed + library)
            if turn is not None:
                for t in range(turn - 1, self.horizon):
                    hits[t] += 1
        return [round(h / self.samples, 4) for h in hits]

    def first_turn(self, order: Sequence[str], hand_size: int = HAND, skip: int | None = None) -> int | None:
        """First turn some line is online for this library order (`skip`: a card bottomed by a mulligan)."""
        cards = [c for i, c in enumerate(order) if i != skip]
        hand = hand_size if skip is None else hand_size - 1
        best: int | None = None
        for i in self.conditions:
            turn = self.conditions[i].first_turn(cards, self.horizon, self.on_the_play, hand)
            if turn is not None and (best is None or turn < best):
                best = turn
        for turn in range(1, (best or self.horizon + 1)):
            for i, line in enumerate(self.lines):
                possible = turn - line.model.delay
                if i in self.conditions or possible < 1:
                    continue
                n = seen_cards(possible, self.on_the_play, hand)
                if self._possible(i, possible, Counter(cards[:n - 1]), Counter(cards[:n])):
                    return turn
        return best

    # -- baseline and profiles ------------------------------------------------------------

    def baseline(self, samples: int = BASELINE_SAMPLES) -> dict[str, Any]:
        """P(some line by T) for a random seven and after a London mulligan to six (sampled)."""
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
        if index in evaluator.conditions:
            curve = evaluator.conditions[index].curve(horizon=evaluator.horizon, on_the_play=evaluator.on_the_play,
                                                      samples=600, known=known)
        else:
            curve = exact_curve(line.model, evaluator.horizon, on_the_play=evaluator.on_the_play, known=known)
        turn = next((t for t, p in enumerate(curve, start=1) if p >= 0.5), evaluator.horizon + 1)
        rank = (turn, -round(curve[-1], 2))
        if best is None or rank < best[0]:
            best = (rank, k, curve)
    if best is None:
        return None
    (turn, _), k, curve = best
    cards = ([f"{land} ×{k}"] if land and k else []) + pieces
    if turn <= evaluator.horizon:
        outcome = f"ligne au tour {turn}, {percent(curve[turn - 1])}"
    else:
        outcome = f"{percent(curve[-1])} d'ici le tour {evaluator.horizon}"
    return {"line": line_label(line), "cards": cards, "lands": k, "curve": curve,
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
    candidates = [("Aucune pièce de ligne, trois terrains", lands[:3] + spells[:4])]
    if not any(c in evaluator.deck.lands for c in best):
        candidates.append(("Les pièces de la meilleure ligne sans terrain", best + spells[:HAND - len(best)]))
    candidates.append(("Un seul terrain, aucune pièce", lands[:1] + spells[:6]))
    for label, hand in candidates:
        if len(hand) != HAND:
            continue
        result = evaluator.evaluate(hand)
        p = result["curve"][-1]
        mulligan.append({"label": label, "hand": hand, "curve": result["curve"], "method": result["method"],
                         "verdict": "garder" if p >= target else "mulligan",
                         "text": f"{label} : {percent(p)} d'ici le tour {search.horizon}"
                                 f" (mulligan à 6 : {percent(target)})"})
    return {"keep": keep, "mulligan": mulligan, "baseline": baseline}


def verdict(curve: Sequence[float], baseline: Mapping[str, Any]) -> str:
    return "garder" if curve[-1] >= baseline["mulligan6"][-1] else "mulligan"
