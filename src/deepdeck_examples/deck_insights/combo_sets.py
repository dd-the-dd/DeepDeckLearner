"""Which sets of cards of a deck may loop, whatever their number, read on the net of the whole deck.

A set may loop when the moves of its cards hold a repetitive vector: firings `x >= 0` with `C x >= 0` and a
strict gain (`combo_net`). That is a property of sets that only grows (a move more never forbids a vector),
so the sets to try are its minimal ones, and they can be listed without a number of cards given in advance:

- a linear program on the whole net gives one vector; its cards are cut down, one by one, to a set that no
  longer holds a vector when any card of it is taken away: a minimal set;
- every other minimal set misses at least one card of that one: forbid each of its cards in turn, and start
  again (Reiter's hitting-set tree). When no branch is left, every minimal set is known (`complete`).

A minimal set the machine could not prove may still loop with a card more, for a reason the net does not
count (timing, haste, a target): `beside` gives the sets one linked card larger. Nothing here is a proof.
"""

from __future__ import annotations

import heapq
import itertools
from collections.abc import Iterator
from typing import Any

from .combo_net import Net, gains

ROOM = 0.05
"""The least gain of a vector whose firings are at most one: twenty firings of one move for one gain at most."""


class Sets:
    """The minimal sets of `net` that hold a repetitive vector with a gain."""

    def __init__(self, net: Net) -> None:
        import numpy as np
        from scipy.sparse import coo_matrix

        self.net = net
        self.moves = [net.moves[i] for i in net.live]
        self.cards = frozenset(c for m in self.moves for c in m.cards)
        self.found: list[frozenset[str]] = []
        self.programs = 0
        """Linear programs solved."""
        self.complete = False
        places = {p: i for i, p in enumerate(sorted({p for m in self.moves for p in m.arcs}, key=repr))}
        entries = [(places[p], j, a) for j, m in enumerate(self.moves) for p, a in m.arcs.items()]
        shape = (len(places), len(self.moves))
        rows, columns, values = zip(*entries, strict=True) if entries else ((), (), ())
        self._matrix = coo_matrix((values, (rows, columns)), shape=shape).tocsc()
        useful = np.array([gains(p) for p in places], dtype=float)
        self._gain = useful @ self._matrix if entries else np.zeros(0)
        self._makes, self._takes = (self._matrix > 0).astype(float), (self._matrix < 0).astype(float)
        self._names = sorted(self.cards)
        self._asks = coo_matrix((np.ones(sum(len(m.cards) for m in self.moves)), (
            [j for j, m in enumerate(self.moves) for _ in m.cards],
            [self._names.index(c) for m in self.moves for c in m.cards])), shape=(len(self.moves), len(self._names))).tocsr()
        self._links: dict[str, set[str]] | None = None

    def _alive(self, cards: frozenset[str]) -> Any:
        """The moves of `cards` left when those that take from a place no other refills are dropped, until none is
        (`Net._fixed`, on arrays)."""
        import numpy as np

        alive = self._asks @ np.array([c not in cards for c in self._names], dtype=float) == 0
        while True:
            dry = (self._makes @ alive.astype(float) == 0).astype(float)
            left = alive & (dry @ self._takes == 0)
            if left.sum() == alive.sum():
                return np.nonzero(left)[0]
            alive = left

    def vector(self, cards: frozenset[str]) -> frozenset[str] | None:
        """The cards of a repetitive vector of `cards`, few of them, None when there is none."""
        import numpy as np
        from scipy.optimize import linprog
        from scipy.sparse import csr_matrix, vstack

        kept = self._alive(cards)  # What the signs already forbid does not go to the solver.
        if not self.moves or not (self._gain[kept] > 0).any():
            return None
        self.programs += 1
        matrix = self._matrix[:, kept].tocsr()
        matrix = matrix[np.diff(matrix.indptr) > 0]
        cost = [1e-3 + len(self.moves[j].cards) for j in kept]
        solved = linprog(cost, A_ub=vstack([-matrix, -csr_matrix(self._gain[kept])]),
                         b_ub=[0.0] * matrix.shape[0] + [-ROOM], bounds=(0, 1), method="highs")
        if not solved.success:
            return None
        return frozenset(c for j, times in zip(kept, solved.x, strict=True) if times > 1e-9 for c in self.moves[j].cards)

    def _minimal(self, cards: frozenset[str]) -> frozenset[str]:
        for card in sorted(cards):
            if card in cards and (left := self.vector(cards - {card})) is not None:
                cards = left
        return cards

    def minimal(self) -> Iterator[frozenset[str]]:
        """Every minimal set, the easiest to reach first."""
        order = itertools.count()
        branches: list[tuple[int, int, frozenset[str]]] = [(0, next(order), frozenset())]
        seen = {frozenset[str]()}
        barren: list[frozenset[str]] = []
        """Cards without which nothing loops: forbidding more is no use."""
        while branches:
            _, _, forbidden = heapq.heappop(branches)
            if any(b <= forbidden for b in barren):
                continue
            known = next((f for f in self.found if not f & forbidden), None)
            if known is None:
                some = self.vector(self.cards - forbidden)
                if some is None:
                    barren.append(forbidden)
                    continue
                known = self._minimal(some)
                self.found.append(known)
                yield known
            for card in sorted(known):
                branch = forbidden | {card}
                if branch not in seen:
                    seen.add(branch)
                    heapq.heappush(branches, (len(branch), next(order), branch))
        self.complete = True

    def beside(self, cards: frozenset[str]) -> Iterator[frozenset[str]]:
        """The sets one linked card larger whose cards all have a part in what can be repeated."""
        if self._links is None:
            self._links = self.net.links()
        for card in sorted({n for c in cards for n in self._links.get(c, ())} - cards):
            larger = cards | {card}
            moves = self.net.survives(larger)
            if moves and frozenset().union(*(m.cards for m in moves)) == larger:
                yield larger
