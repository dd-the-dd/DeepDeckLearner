"""The count credit of the relaxed h (`relaxed.py`): moves that give a count, read when it is highest.

The relaxed graph fires a move in the first layer it can. One that gives a count (a drain equal to my
symbols) then gives the count of that layer, for good: its card is spent. With the credit it gives the
difference each time the count grows, its firings unchanged. Two bounds keep that from inflating:

- a count (`Row`) is at most what the marking holds plus, for every firing so far, what the firing nets on
  it. `hi` alone counts a permanent again in each zone it goes through (new, untapped, tapped, attacking);
  a move from one zone to another nets 0. A move does not count what it brings itself: it reads the count
  before it;
- the ways to make one card share its copies (`Cell`): the graph fires them all, each within the card's
  budget, but together they give a place at most what the best of them give with the copies there are.

Both hold for any real sequence of moves: every real firing spends a copy, reads at most the marking plus
what the firings before it netted, and the graph fires each move at least as often. So the relaxed world
still reaches everything the real one does.

This module holds the tables, built once per net, which Python and the net kernel read alike. A net with
no output that reads a count has none (`build` returns None): its h is computed as without the credit.
Off by default: `DEEPDECK_COUNT_CREDIT=1`.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .petri_net import Expr, Lin

if TYPE_CHECKING:
    from .relaxed import _Compiled

ENABLED = os.environ.get("DEEPDECK_COUNT_CREDIT", "").strip().lower() not in {"", "0", "false", "off", "no"}
"""The flag: off unless `DEEPDECK_COUNT_CREDIT` is set."""


@dataclass
class Row:
    """A weight of one output that counts places, and what each firing of the net nets on it."""

    owner: str
    weight: Expr
    own: float = 0.0
    """What one firing of the owner nets on it itself."""
    alone: list[tuple[str, float]] = field(default_factory=list)
    """(transition, its net gain a firing), for those that share no card."""
    shared: dict[tuple[str, float], list[tuple[str, float]]] = field(default_factory=dict)
    """(a card's place, the copies a firing spends) -> the ways to make it, with their net gains."""
    loose: list[tuple[str, str | None]] = field(default_factory=list)
    """Transitions whose gain is not a fixed number: once one fires, only `hi` bounds the count. With a
    place, it is a transfer from there, which gives nothing while the place never held a token."""


@dataclass
class Cell:
    """What some transitions give one place, credited together."""

    place: str
    source: str | None
    """The place of the card its members share (None: one transition alone)."""
    spends: float
    members: list[tuple[str, list[tuple[float | None, int]]]]
    """(transition, its arcs to `place`: the weight's constant value, or None and its row)."""


@dataclass
class Tables:
    cells: list[Cell]
    rows: list[Row]
    cells_of: dict[str, list[int]]
    wake: dict[str, list[int]]
    """The cells to read again when a place grows: it is counted there, or holds their card."""
    plain: dict[str, tuple[tuple[str, Expr, float | None], ...]]
    """The outputs of a transition that are in no cell."""


def card_place(c: _Compiled, consumers: dict[str, int]) -> tuple[str, float] | None:
    """The place whose tokens the ways to make one card share, and how many a firing spends: the one of
    `c`'s own card when it spends it, else the conserved place the fewest transitions spend. Any would
    be a true bound; that one is the tightest. (Mana is no card.)"""
    spent = [(p, v) for p, _, conserved, v, _ in c.consumed_c
             if conserved and v is not None and v > 0 and not p.startswith("mana:")]
    if not spent:
        return None
    return min(spent, key=lambda pv: (not (c.t.card and pv[0].endswith(f":{c.t.card}")), consumers[pv[0]], pv[0]))


def build(compiled: Sequence[_Compiled]) -> Tables | None:
    """The tables of a compiled relaxation, None when no output of it reads a count."""
    if not any(c.counting for c in compiled):
        return None
    consumers: dict[str, int] = defaultdict(int)
    for c in compiled:
        for p in {arc[0] for arc in c.consumed_c}:
            consumers[p] += 1
    ways: dict[tuple[str, float], list[_Compiled]] = defaultdict(list)
    for c in compiled:
        key = card_place(c, consumers)
        if key is not None:
            ways[key].append(c)
    group = {c.t.id: key for key, members in ways.items() if len(members) > 1 for c in members}
    rows: list[Row] = []
    reading: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    """place -> row -> the place's coefficient there."""

    def arcs(c: _Compiled, place: str) -> list[tuple[float | None, int]]:
        out: list[tuple[float | None, int]] = []
        for p, w, value in c.outputs_c:
            if p != place:
                continue
            out.append((value, len(rows) if value is None else -1))
            if value is None:
                for coef, q, harmful in w.terms if type(w) is Lin else ():
                    if coef > 0 and not harmful:
                        reading[q][len(rows)] += coef
                rows.append(Row(c.t.id, w))
        return out

    cells: list[Cell] = []
    for key, members in ways.items():
        if len(members) > 1:
            for place in dict.fromkeys(arc[0] for c in members for arc in c.outputs_c):
                giving = [c for c in members if any(arc[0] == place for arc in c.outputs_c)]
                cells.append(Cell(place, key[0], key[1], [(c.t.id, arcs(c, place)) for c in giving]))
    for c in compiled:
        if c.t.id not in group:
            cells += [Cell(place, None, 1.0, [(c.t.id, arcs(c, place))]) for place, _, _ in c.counting]
    for c in compiled:
        _net_gains(c, rows, reading, group.get(c.t.id))
    cells_of: dict[str, list[int]] = defaultdict(list)
    wake: dict[str, list[int]] = defaultdict(list)
    inside: set[tuple[str, str]] = set()
    for i, cell in enumerate(cells):
        places = set() if cell.source is None else {cell.source}
        for tid, given in cell.members:
            cells_of[tid].append(i)
            inside.add((tid, cell.place))
            for value, row in given:
                if value is None:
                    places |= rows[row].weight.helpful(True)
        for p in sorted(places):
            wake[p].append(i)
    plain = {c.t.id: tuple(arc for arc in c.outputs_c if (c.t.id, arc[0]) not in inside) for c in compiled}
    return Tables(cells, rows, dict(cells_of), dict(wake), plain)


def _net_gains(c: _Compiled, rows: list[Row], reading: dict[str, dict[int, float]],
               card: tuple[str, float] | None) -> None:
    """Write what one firing of `c` nets on each row: what it puts on the places counted, less what it
    takes there. A place it fills by a count, or by a transfer from a place counted less, is `loose`."""
    nets: dict[int, float] = defaultdict(float)
    loose: set[int] = set()
    moved: set[tuple[int, str]] = set()
    for p, _, value in c.outputs_c:
        for row, coef in reading.get(p, {}).items():
            nets[row] += coef * (value or 0.0)
            if value is None:
                loose.add(row)
    for p, _, _, value, _ in c.consumed_c:
        for row, coef in reading.get(p, {}).items():
            nets[row] -= coef * (value or 0.0)
    for source, target in c.transfers:
        before = reading.get(source, {})
        moved.update((row, source) for row, coef in reading.get(target, {}).items() if before.get(row, 0.0) < coef)
    for row in sorted(loose):
        rows[row].loose.append((c.t.id, None))
    for row, source in sorted(moved):
        rows[row].loose.append((c.t.id, source))
    for row, gain in sorted(nets.items()):
        if gain <= 0 or row in loose:
            continue
        if rows[row].owner == c.t.id:
            rows[row].own = gain
        if card is None:
            rows[row].alone.append((c.t.id, gain))
        else:
            rows[row].shared.setdefault(card, []).append((c.t.id, gain))


def best(given: list[tuple[float, int]], copies: float) -> float:
    """The most some firings give when only `copies` of them can be real: `given` is (what one gives,
    how many fired) per way, taken best first."""
    if sum(n for _, n in given) <= copies:
        return sum(x * n for x, n in given)
    total = 0.0
    for x, n in sorted(given, key=lambda item: -item[0]):
        take = min(float(n), copies)
        if take > 0:
            total += x * take
            copies -= take
    return total
