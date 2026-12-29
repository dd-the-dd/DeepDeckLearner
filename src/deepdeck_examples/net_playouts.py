"""What each move is worth from its playouts, however few there are and however far each one went (Playbook v5).

A clock stops the playouts at any moment: some moves have more of them than others, on other deals, and the last ones
were cut after a turn or two. All of it counts, without favouring a move for the luck of its deals:

- a playout cut after `t` turns is read there, and brought to the end by what the turns after `t` changed on average in
  the playouts that saw them (whichever the move): so moves are compared at the depth they have in common;
- what a deal is worth to every move is separated from what the move is worth (the same deals serve all of them): a move
  tried on one lucky deal gets no credit for it;
- each move starts from its first score, which counts for as many playouts as the chance in a playout calls for
  (`trust`): one playout moves a score a little, twenty make it.

With as many complete playouts for every move, this is the plain average of each, drawn to its first score."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

PRIOR = 2
"""The playouts a first score counts for while nothing says how much a playout varies."""
FREE = 1e-6
"""What a deal's own worth is held back by when nothing says how much deals differ: next to nothing, so that only
moves tried on the same deal are compared through it."""

HELD = 1e9
"""The same when deals are worth nothing of their own: a deal's worth is then 0, to a billionth."""


@dataclass(frozen=True)
class Score:
    mean: float
    error: float
    """The standard error of `mean` (0 when nothing varied, or nothing says how much it does)."""
    playouts: int
    """The playouts it rests on, cut ones included."""


def spread(got: Mapping[str, Sequence[float]], first: Mapping[str, float]) -> tuple[float, float, float] | None:
    """(the chance in a playout, what sets the moves apart, how much deals differ), as variances; None with fewer
    than two moves played on two deals. The n-th value of each move is on the n-th deal."""
    n = min(map(len, got.values()), default=0)
    if n < 2 or len(got) < 2:
        return None
    rows = {k: list(v[:n]) for k, v in got.items()}
    middle = statistics.mean(x for v in rows.values() for x in v)
    deal = [statistics.mean(v[i] for v in rows.values()) - middle for i in range(n)]
    chance = sum((x - statistics.mean(v) - deal[i]) ** 2 for v in rows.values() for i, x in enumerate(v)) \
        / ((len(rows) - 1) * (n - 1))
    apart = statistics.mean((statistics.mean(v) - first[k]) ** 2 for k, v in rows.items()) - chance / n
    return chance, max(apart, statistics.pvariance(first.values()), 1e-9), max(0.0, statistics.variance(deal) - chance / len(rows))


def trust(got: Mapping[str, Sequence[float]], first: Mapping[str, float]) -> float:
    """How many playouts the first scores count for: the chance in a playout over what sets the moves apart, both read
    from the playouts. The deals are the same for every move, so what a deal is worth to all of them is not chance.
    Three lucky deals do not undo a clear difference; a move the playouts put far ahead every time needs no more."""
    found = spread(got, first)
    return PRIOR if found is None else found[0] / found[1]


@dataclass(frozen=True)
class Fit:
    """The scores, and how they err together: two moves tried on the same deals err alike, their gap less than each."""

    scores: dict[str, Score]
    chance: float
    """The variance of one whole playout, its deal's own worth left out; 0 when nothing varied, or nothing says it."""
    varied: bool
    """Whether two moves at least were played to the depth reached on two deals: else `chance` was not read."""
    inverse: list[list[float]]

    def apart(self, one: str, other: str) -> float:
        """The standard error of the gap between two moves."""
        keys = list(self.scores)
        i, j = keys.index(one) + 1, keys.index(other) + 1
        return math.sqrt(max(0.0, self.chance * (self.inverse[i][i] + self.inverse[j][j] - self.inverse[i][j] - self.inverse[j][i])))

    def at_stake(self) -> float:
        """What stopping here is expected to cost, on the values' scale: over the other moves, how far each may be above
        the best one, times the odds of it, for the error left in their gap. 0 when they cannot be told apart at all
        by more playouts (each deal said the same of them), or when one is far ahead."""
        best = max(self.scores, key=lambda k: self.scores[k].mean)
        return sum(_above(self.scores[best].mean - x.mean, self.apart(best, k)) for k, x in self.scores.items() if k != best)


def _above(gap: float, error: float) -> float:
    """The mean of what a normal of mean `-gap` and this error has above 0."""
    if error <= 0:
        return 0.0
    z = gap / error
    return error * (math.exp(-z * z / 2) / math.sqrt(2 * math.pi) - z * math.erfc(z / math.sqrt(2)) / 2)


def scores(ends: Mapping[str, Mapping[int, Sequence[float]]], over: Mapping[str, set[int]], prior: Mapping[str, float],
           turns: int) -> dict[str, Score] | None:
    """Each move's score (`fitted`); None when fewer than two moves were played."""
    found = fitted(ends, over, prior, turns)
    return found.scores if found is not None else None


def fitted(ends: Mapping[str, Mapping[int, Sequence[float]]], over: Mapping[str, set[int]], prior: Mapping[str, float],
           turns: int) -> Fit | None:
    """Each move's score. `ends`: by move and deal, the value read after each turn played; `over`: the deals played to
    the end; `prior`: the first scores (every move has one); `turns`: the length of a whole playout. None when fewer
    than two moves were played: nothing was compared, the first scores stand."""
    played = {k: {n: list(v) for n, v in ends.get(k, {}).items() if v} for k in prior}
    if sum(map(bool, played.values())) < 2:
        return None
    for k, deals in played.items():
        for n in over.get(k, ()):
            if n in deals:
                deals[n] += deals[n][-1:] * (turns - len(deals[n]))  # (a game over stays so)
    every = [v for deals in played.values() for v in deals.values()]
    deepest = max(map(len, every))
    rest = [0.0] * (deepest + 1)  # what the turns after the t-th change on average
    for t in range(deepest - 1, 0, -1):
        rest[t] = rest[t + 1] + statistics.mean(v[t] - v[t - 1] for v in every if len(v) > t)
    read = {k: {n: (v[-1] + rest[len(v)], len(v) / turns) for n, v in deals.items()} for k, deals in played.items()}

    centre = statistics.mean(prior.values())
    whole: dict[str, list[float]] = {}
    for k, placed in read.items():
        row: list[float] = []
        while len(row) in placed and len(played[k][len(row)]) >= deepest:
            row.append(placed[len(row)][0])
        if len(row) >= 2:
            whole[k] = row
    common = min(map(len, whole.values()), default=0)
    about = statistics.mean(x for v in whole.values() for x in v[:common]) if whole else 0.0
    held = statistics.mean(prior[k] for k in whole) if whole else 0.0
    varied = spread(whole, {k: prior[k] - held + about for k in whole})
    draw, free = float(PRIOR), FREE
    chance = 0.0
    if varied is not None:
        chance, apart, between = varied
        draw = chance / apart
        free = min(HELD, chance / between) if between > 0 else HELD
    draw, free = max(draw, 1e-9), max(free, FREE)

    # y = level + first score + u (the move, held to 0 by `draw`) + b (the deal, held to 0 by `free`): least squares,
    # the deals eliminated
    keys = list(prior)
    size = len(keys) + 1
    left = [[0.0] * size for _ in range(size)]
    right = [0.0] * size
    for n in sorted({n for deals in read.values() for n in deals}):
        here = [(i, *read[k][n]) for i, k in enumerate(keys, 1) if n in read[k]]
        weight = sum(w for _, _, w in here)
        total = weight + free
        gone = sum(w * (y - prior[keys[i - 1]] + centre) for i, y, w in here) / total
        kept = free / total
        left[0][0] += weight * kept
        for i, y, w in here:
            residue = w * (y - prior[keys[i - 1]] + centre - gone)
            right[0] += residue
            right[i] += residue
            left[0][i] += w * kept
            left[i][0] += w * kept
            left[i][i] += w
            for j, _, other in here:
                left[i][j] -= w * other / total
    for i in range(1, size):
        left[i][i] += draw
    inverse = _inverse(left)
    fit = [sum(a * b for a, b in zip(row, right, strict=True)) for row in inverse]
    return Fit({k: Score(fit[0] + prior[k] - centre + fit[i], math.sqrt(max(0.0, chance * inverse[i][i])), len(played[k]))
                for i, k in enumerate(keys, 1)}, chance, varied is not None, inverse)


def _inverse(matrix: Sequence[Sequence[float]]) -> list[list[float]]:
    size = len(matrix)
    rows = [[*row, *(float(i == j) for j in range(size))] for i, row in enumerate(matrix)]
    for i in range(size):
        pivot = max(range(i, size), key=lambda r: abs(rows[r][i]))
        rows[i], rows[pivot] = rows[pivot], rows[i]
        head = rows[i][i]
        rows[i] = [x / head for x in rows[i]]
        for r in range(size):
            if r != i and rows[r][i]:
                by = rows[r][i]
                rows[r] = [x - by * y for x, y in zip(rows[r], rows[i], strict=True)]
    return [row[size:] for row in rows]
