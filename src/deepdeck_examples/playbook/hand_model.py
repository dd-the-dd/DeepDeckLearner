"""A fast estimate of an opening hand's line odds, from the playbook's JSON lines.

`effect_graph.hands.HandEvaluator` is exact but needs the line search objects and
milliseconds to seconds per hand; a mulligan decision gets microseconds here:

- a line is a set of groups (any one card of a group fills it) and a mana total;
- a group the hand holds is filled; another one is drawn by turn T with the
  hypergeometric odds of its copies left in the library;
- the land drops: lands in hand plus lands drawn must reach min(mana, T); the number
  of lands drawn is summed over (exact), the groups are drawn from the other cards;
- given the lands drawn, the groups are taken as independent and the lines as a noisy-or;
- a Commander deck's commander (`always`) waits in the command zone: it is in every hand and
  never in the library, so it fills its groups without being drawn or kept.

The approximation is consistent rather than exact: a hand is only ever compared
with the baselines this same model computes (random seven, mulligan to six, five),
sampled when the playbook is compiled.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from math import comb
from typing import Any

KEEP_TURNS = (4, 6)
"""The value of a hand is the mean of P(some line by these turns)."""
BASELINE_SAMPLES = 600
HAND = 7


@lru_cache(maxsize=65536)
def _none_drawn(library: int, copies: int, draws: int) -> float:
    """P(no copy among `draws` cards from a `library` holding `copies`)."""
    if copies <= 0 or draws <= 0:
        return 1.0
    if draws > library - copies:
        return 0.0
    return comb(library - copies, draws) / comb(library, draws)


@lru_cache(maxsize=65536)
def _pmf(library: int, copies: int, draws: int, k: int) -> float:
    """P(exactly `k` copies among `draws` cards from a `library` holding `copies`)."""
    total = comb(library, draws)
    return comb(copies, k) * comb(library - copies, draws - k) / total if total else 0.0


@dataclass(frozen=True)
class HandLine:
    groups: tuple[frozenset[str], ...]
    mana: int
    earliest: int
    """First turn the line's own curve is above zero (fast mana lines start before their mana)."""


@dataclass(frozen=True)
class HandModel:
    copies: Mapping[str, int]
    lands: frozenset[str]
    lines: tuple[HandLine, ...]
    on_the_play: bool
    turns: tuple[int, ...] = KEEP_TURNS
    always: frozenset[str] = frozenset()
    """Cards every hand holds without drawing them (the commander); not in `copies`."""

    @property
    def pieces(self) -> frozenset[str]:
        return frozenset(c for line in self.lines for group in line.groups for c in group)

    @property
    def size(self) -> int:
        return sum(self.copies.values())

    @classmethod
    def from_json(cls, data: Mapping[str, Any], on_the_play: bool) -> HandModel:
        lines = []
        for line in data.get("lines") or []:
            groups = tuple(frozenset(str(c) for c in g.get("cards") or []) for g in line.get("groups") or [])
            groups = tuple(g for g in groups if g)
            if groups:
                lines.append(HandLine(groups, int(line.get("mana") or 0), int(line.get("earliest") or 1)))
        turns = tuple(int(t) for t in data.get("turns") or KEEP_TURNS)
        always = frozenset(str(n) for n in data.get("commander") or [])
        return cls({str(k): int(v) for k, v in (data.get("copies") or {}).items() if str(k) not in always},
                   frozenset(str(n) for n in data.get("lands") or []), tuple(lines), on_the_play, turns, always)

    def draws(self, turn: int) -> int:
        return turn - 1 if self.on_the_play else turn

    def turn_odds(self, kept: Counter[str], left: Mapping[str, int], library: int, turn: int) -> float:
        """P(some line by `turn`), conditioned on the number of lands drawn: the land drops are
        shared by every line, so they are summed over rather than taken as independent."""
        draws = min(self.draws(turn), library)
        lands_left = sum(n for c, n in left.items() if c in self.lands)
        spells_left = library - lands_left
        lands_kept = sum(n for c, n in kept.items() if c in self.lands)
        live = [line for line in self.lines if turn >= line.earliest]
        if not live:
            return 0.0
        total = 0.0
        for drawn in range(0, min(draws, lands_left) + 1):
            weight = _pmf(library, lands_left, draws, drawn)
            if weight < 1e-7:
                continue
            miss = 1.0
            for line in live:
                if lands_kept + drawn < min(line.mana, turn):
                    continue
                p = 1.0
                for group in line.groups:
                    if any(kept[c] for c in group) or group & self.always:
                        continue
                    land_copies = sum(left.get(c, 0) for c in group if c in self.lands)
                    spell_copies = sum(left.get(c, 0) for c in group if c not in self.lands)
                    p *= 1.0 - (_none_drawn(spells_left, spell_copies, draws - drawn)
                                * _none_drawn(lands_left, land_copies, drawn))
                    if p <= 0.0:
                        break
                miss *= 1.0 - p
            total += weight * (1.0 - miss)
        return min(1.0, total)

    def value(self, kept: Sequence[str], seen: Sequence[str] | None = None) -> float:
        """Mean over `turns` of P(some line by T) for the `kept` cards; `seen` (the seven cards
        a London mulligan looked at, kept ones included) are out of the library: the others
        went to the bottom."""
        if not self.lines:
            return 0.0
        kept_counts = Counter(kept)
        out = Counter(seen) if seen is not None else kept_counts
        left = {name: max(0, n - out[name]) for name, n in self.copies.items()}
        library = max(1, self.size - sum(out.values()))
        return sum(self.turn_odds(kept_counts, left, library, turn) for turn in self.turns) / len(self.turns)

    def keep_order(self, hand: Sequence[str]) -> list[int]:
        """Indexes of `hand`, the first one the card worth the least to keep (the one a
        London mulligan bottoms first): removed greedily by the value the hand loses."""
        remaining = list(range(len(hand)))
        order: list[int] = []
        while remaining:
            base = [hand[i] for i in remaining]
            best = min(remaining, key=lambda i: (
                -round(self.value([hand[j] for j in remaining if j != i], base), 4),
                hand[i] in self.pieces, hand[i] not in self.lands, i))
            order.append(best)
            remaining.remove(best)
        return order

    def bottom(self, hand: Sequence[str], count: int) -> list[str]:
        """The cards kept after putting `count` of `hand` on the bottom."""
        if count <= 0:
            return list(hand)
        removed = set(self.keep_order(hand)[:count])
        return [c for i, c in enumerate(hand) if i not in removed]

    def marginal(self, hand: Sequence[str]) -> dict[int, float]:
        """What each card of the hand adds to its value (index -> value lost without it)."""
        whole = self.value(hand)
        return {i: whole - self.value([c for j, c in enumerate(hand) if j != i], hand) for i in range(len(hand))}

    def baselines(self, *, samples: int = BASELINE_SAMPLES, seed: int = 20261212,
                  extra: Mapping[str, float] | None = None) -> dict[str, dict[str, float]]:
        """The mean value of a random seven and after a London mulligan to six and five, sampled
        (the bottomed cards chosen by `bottom`). `extra`: a per-card bonus (matchup cut values)
        whose mean over the kept cards is reported the same way."""
        library = [n for n, k in sorted(self.copies.items()) for _ in range(k)]
        rng = random.Random(seed + (0 if self.on_the_play else 1))
        values = {7: 0.0, 6: 0.0, 5: 0.0}
        bonus = {7: 0.0, 6: 0.0, 5: 0.0}
        for _ in range(samples):
            rng.shuffle(library)
            seven = library[:HAND]
            order = self.keep_order(seven)
            for size in values:
                removed = set(order[:HAND - size])
                kept = [c for i, c in enumerate(seven) if i not in removed]
                values[size] += self.value(kept, seven)
                if extra:
                    bonus[size] += cut_bonus(kept, extra)
        return {"value": {str(k): round(v / samples, 4) for k, v in values.items()},
                "cut": {str(k): round(v / samples, 4) for k, v in bonus.items()}}


CUT_CAP = 0.25
"""The cut values of a hand count up to this much (several answers to one line overlap)."""


def cut_bonus(kept: Sequence[str], cut_values: Mapping[str, float]) -> float:
    """Matchup answers in hand: the sum of the distinct cards' cut values, capped."""
    return min(CUT_CAP, sum(cut_values.get(name, 0.0) for name in set(kept)))
