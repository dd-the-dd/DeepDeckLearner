"""How much more life can the resources left still take this main phase?

A long line made of small steps (a creature sacrificed, a counter, a point of life) is lost long
before it fails: the sacrifice wasted at move 3 is missed at move 25. The distance of the subgoal search
sees one step ahead; this module counts the whole rest of the turn at once.

**The program.** The state equation of the net (Murata 1989, section IV): let `x[t] >= 0` be how often
each of my moves fires from here on. A place never gives more tokens than it holds and gets:

    maximise    sum over t of  x[t] * (life t takes from the opponent)
    subject to  for each place p:  sum over t of  x[t] * (taken from p - put in p)  <=  tokens in p

The order of the moves, what they only read and most guards are left out, so what it finds is optimistic:
the value is read as "at most about this much". Weights that read the marking count at their least
where they are paid and at their most where they are made. Four facts are added back, without which
the value says nothing:

- a move whose inputs can never be there is left out (counted once, by the places reached);
- a creature that dies of a lowered toughness uses up what lowered it (`shrunk:<kind>`), as much as it
  still takes now, its counters and what it took already read; one that lowers every creature lowers
  each card once, whatever it comes back as (`shrunkCard:<card>`);
- mana and the creatures tapped for a cost (`cvk:`) pay the whole cost together (`both:<side>`);
- a move is made a whole number of times: a quarter of a creature that dies takes no life. Read only where the
  value reaches the life left (`Program.reaches`).

`ResourceBound.margin` is that value less the opponent's life. Below zero, no line of this main
phase is expected to win; above, a larger margin is more room for waste. It orders and prunes a search
for a line (`line_search.py`); it proves nothing, either way: combat, the other ways to win and
the opponent's moves are not in it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

from .petri_net import Expr, Least, Lin, PetriNet, Transition, Unless

LEFT_OUT = frozenset({"pass", "attack", "block", "hit", "strike", "combat", "assign", "claim", "draw", "lose", "clear"})
"""The kinds of transitions that are no move of a main phase, or only end it."""
NO_ROW = ("below:", "drawing:", "drawReq:", "phase:", "window:", "leftThisTurn", "boost", "tough", "fired:")
"""The places that are no resource: order, permissions, and the totals creatures wear."""
SHRUNK = "shrunk:"
SHRUNK_CARD = "shrunkCard:"
BOTH = "both:"
TOUGHNESS = ("toughEot:", "tough:")
COUNTED = frozenset({"bf", "tapped", "new", "gy", "hand"})
"""The zones whose cards of one kind a weight may count."""
MANY = 12.0
"""What a weight that counts something not there yet may count at most."""
PIVOTS = 20000
WHOLE = 60
"""The programs solved at most to tell whether whole numbers of moves are enough."""
Cap = Callable[[str], float]
Column = tuple[tuple[tuple[str, float], ...], float]
"""(what one firing takes from each place, less what it puts there; the life it takes)."""


def _kind(place: str) -> str:
    return ":".join(place.split(":")[1:3])


def _base(kind: str) -> str:
    """A kind without its keywords ("me:Bear [flying]" -> "me:Bear")."""
    return kind.split(" [")[0]


def most(e: Expr, cap: Cap) -> float:
    """The weight at its most, `cap(kind)` cards of a kind counted."""
    if isinstance(e, Least):
        return min(most(e.a, cap), most(e.b, cap))
    if isinstance(e, Unless):
        return most(e.inner, cap)
    if not isinstance(e, Lin):
        return MANY
    best: dict[str, float] = {}  # (the zones of one kind share its cards)
    for coef, place, _ in e.terms:
        if coef > 0:
            best[_kind(place)] = max(best.get(_kind(place), 0.0), coef)
    return max(e.floor, e.const + sum(coef * cap(kind) for kind, coef in best.items()))


def least(e: Expr) -> float:
    """The weight at its least."""
    if isinstance(e, Least):
        return min(least(e.a), least(e.b))
    if not isinstance(e, Lin):
        return 0.0
    return max(e.floor, e.const) if all(coef > 0 for coef, _, _ in e.terms) else e.floor


def lowest(e: Expr) -> float:
    """The most a weight may take away (a shrink), below zero."""
    if isinstance(e, Least):
        return min(lowest(e.a), lowest(e.b))
    if isinstance(e, Lin) and any(coef < 0 for coef, _, _ in e.terms):
        return e.floor
    return least(e)


def _whole(e: Expr) -> float:
    """A cost before the creatures tapped for it are taken off; any other weight at its least."""
    if isinstance(e, Lin) and e.terms and all(p.startswith("cvk:") for _, p, _ in e.terms):
        return e.const
    return least(e)


def _counts(e: Expr) -> set[str]:
    return {_kind(p) for p in e.places()}


def _same_tokens(place: str) -> str:
    """The tokens kept below a waiting object are the same tokens (`below:1:X` -> `X`)."""
    parts = place.split(":", 2)
    return parts[2] if parts[0] == "below" and len(parts) == 3 else place


class Program:
    """`c.x` at its most for `a.x <= b`, `x >= 0` (`b >= 0`): the simplex method on a dense table, for small
    programs (a hundred rows). `b` is moved by a millionth against ties. `best` is infinite when nothing holds it."""

    def __init__(self, a: Any, b: Any, c: Any) -> None:
        rows, self.moves = a.shape
        n = self.moves
        table = self.table = np.zeros((rows + 1, n + rows + 1))
        table[:rows, :n] = a
        table[:rows, n:n + rows] = np.eye(rows)
        table[:rows, -1] = b + np.random.default_rng(1).uniform(1e-6, 2e-6, rows)
        table[-1, :n] = -c
        self.base = list(range(n, n + rows))
        self.unbounded = False
        for _ in range(PIVOTS):
            j = int(np.argmin(table[-1, :-1]))
            if table[-1, j] > -1e-7:
                break
            column = table[:rows, j]
            ok = column > 1e-9
            if not ok.any():
                self.unbounded = True
                break
            ratio = np.full(rows, np.inf)
            ratio[ok] = table[:rows, -1][ok] / column[ok]
            self._pivot(int(np.argmin(ratio)), j)

    @property
    def best(self) -> float:
        return float("inf") if self.unbounded else float(self.table[-1, -1])

    def _pivot(self, i: int, j: int) -> None:
        table = self.table
        table[i] /= table[i, j]
        factor = table[:, j].copy()
        factor[i] = 0.0
        there = np.nonzero(factor)[0]
        table[there] -= np.outer(factor[there], table[i])
        self.base[i] = j

    def _split(self) -> int | None:
        """The row of the move fired the least whole number of times, None when all are whole."""
        fired = np.array([self.table[i, -1] if j < self.moves else 0.0 for i, j in enumerate(self.base)])
        off = np.abs(fired - np.round(fired))
        i = int(np.argmax(off)) if len(off) else 0
        return i if len(off) and off[i] >= 1e-3 else None

    def _branch(self, i: int, up: bool) -> Program | None:
        """The program with the move of row `i` fired at most (`up`: at least) the whole number next to
        what it fires here: one more row, then the dual simplex. None when nothing solves it."""
        table, rows = self.table, len(self.base)
        width = table.shape[1]
        out = object.__new__(Program)
        out.moves, out.unbounded = self.moves, False
        out.base = [*self.base, width - 1]
        new = out.table = np.zeros((rows + 2, width + 1))
        for old, to in ((slice(0, rows), slice(0, rows)), (slice(rows, rows + 1), slice(rows + 1, rows + 2))):
            new[to, :width - 1], new[to, -1] = table[old, :-1], table[old, -1]
        value = table[i, -1]
        new[rows, :width - 1] = table[i, :-1] if up else -table[i, :-1]
        new[rows, self.base[i]] = 0.0
        new[rows, width - 1] = 1.0
        new[rows, -1] = value - np.ceil(value) if up else np.floor(value) - value
        for _ in range(PIVOTS):
            low = int(np.argmin(new[:-1, -1]))
            if new[low, -1] > -1e-7:
                return out
            negative = new[low, :-1] < -1e-9
            if not negative.any():
                return None
            ratio = np.full(width, np.inf)
            ratio[negative] = np.maximum(new[-1, :-1][negative], 0.0) / -new[low, :-1][negative]
            out._pivot(low, int(np.argmin(ratio)))
        return out

    def reaches(self, goal: float, programs: int) -> bool:
        """Whether whole numbers of firings may reach `goal`: branch and bound. Yes too when
        `programs` were not enough to tell."""
        todo: list[Program] = [self]
        for _ in range(programs):
            if not todo:
                return False
            here = todo.pop()
            if here.best < goal - 1e-3:
                continue
            i = None if here.unbounded else here._split()
            if i is None:
                return True
            todo += [p for up in (False, True) if (p := here._branch(i, up)) is not None]
        return bool(todo)


class ResourceBound:
    """The program of one net and one player, prepared once (`margin`)."""

    def __init__(self, net: PetriNet, player: str = "me") -> None:
        self.net = net
        self.player = player
        self.opponent = next(q for q in net.players if q != player)
        self.goal = f"lifeLost:{self.opponent}"
        self._moves: list[tuple[Transition, int, list[str], list[str], dict[str, float]]] = []
        """(the move, how many places it needs, those it fills, the kinds its weights count, the toughness
        each kind dies at least with by it)"""
        self._needed: dict[str, list[int]] = defaultdict(list)
        self._free: list[int] = []
        self._columns: dict[tuple[Any, ...], Column] = {}
        for t in net.transitions.values():
            if t.kind != "die" and (t.side == self.opponent or t.kind in LEFT_OUT):
                continue
            need = {_same_tokens(p) for p, w in (*t.inputs, *t.reads) if least(w) > 0}
            made = {_same_tokens(p) for p, w in t.outputs if most(w, lambda _: MANY) > 0} | {_same_tokens(p) for _, p in t.transfers}
            counted: set[str] = set()
            for p, w in t.outputs:
                counted |= _counts(w)
                if p.startswith(TOUGHNESS):
                    counted.add(p.split(":", 1)[1])
            dying: dict[str, float] = {}
            for g in t.guards:
                if g.place.startswith(TOUGHNESS) and g.op == "<=" and isinstance(g.rhs, Lin) and g.rhs.terms and g.rhs.const < 0:
                    dying[g.place.split(":", 1)[1]] = -g.rhs.const
            i = len(self._moves)
            self._moves.append((t, len(need), sorted(made), sorted(counted), dying))
            for p in need:
                self._needed[p].append(i)
            if not need:
                self._free.append(i)

    def _column(self, i: int, cap: Cap, worn: Cap) -> Column:
        """What one firing of the move `i` takes, puts and gains. `worn(kind)`: what the kind's toughness has
        gained or lost now."""
        t, _, _, counted, dying = self._moves[i]
        key = (i, *(cap(kind) for kind in counted), *(worn(kind) for kind in dying))
        known = self._columns.get(key)
        if known is not None:
            return known
        takes: dict[str, float] = defaultdict(float)
        shrunk: dict[str, float] = defaultdict(float)
        gain = 0.0
        costs = [(_same_tokens(p), w) for p, w in t.inputs]
        if t.generic is not None:
            costs.append((f"mana:{t.generic[0]}", t.generic[1]))
        for p, w in costs:
            if not p.startswith(NO_ROW):
                takes[p] += least(w)
            if p.startswith("mana:") and p.count(":") == 1:
                takes[BOTH + p[5:]] += _whole(w)
        for place, w in t.outputs:
            p = _same_tokens(place)
            if p == self.goal:
                gain += most(w, cap)
            elif p.startswith(TOUGHNESS):
                kind = p.split(":", 1)[1]
                shrink = min(0.0, lowest(w)) * cap(kind)
                takes[SHRUNK + kind] += shrink
                card = SHRUNK_CARD + _base(kind)
                shrunk[card] = min(shrunk[card], shrink)
            elif not p.startswith(NO_ROW):
                takes[p] -= most(w, cap)
                zone, _, rest = p.partition(":")
                if zone == "mana" and ":" not in rest or zone == "cvk":
                    takes[BOTH + rest.split(":")[0]] -= most(w, cap)
        for kind, toughness in dying.items():
            left = max(0.0, toughness + worn(kind))
            takes[SHRUNK + kind] += left
            takes[SHRUNK_CARD + _base(kind)] += left
        for card, shrink in shrunk.items():
            takes[card] += shrink
        done = self._columns[key] = tuple(sorted((p, v) for p, v in takes.items() if v)), gain
        return done

    @staticmethod
    def _shifts(t: Transition) -> list[Column]:
        """The transfers of a move, token by token: how many go is not known, only that none is made."""
        pairs = [(_same_tokens(a), _same_tokens(b)) for a, b in t.transfers]
        return [(tuple(sorted(((a, 1.0), (b, -1.0)))), 0.0) for a, b in pairs
                if a != b and not a.startswith(NO_ROW) and not b.startswith(NO_ROW)]

    def _reachable(self, held: Mapping[str, float]) -> list[int]:
        """The moves whose places may all hold a token one day, none ever taken away."""
        lacks = [n for _, n, *_ in self._moves]
        live = list(self._free)
        got: set[str] = set()
        queue = [p for p, v in held.items() if v > 0]
        for i in live:
            queue += self._moves[i][2]
        while queue:
            p = queue.pop()
            if p in got:
                continue
            got.add(p)
            for i in self._needed.get(p, ()):
                lacks[i] -= 1
                if lacks[i] == 0:
                    live.append(i)
                    queue += self._moves[i][2]
        return live

    def margin(self, marking: Mapping[str, float]) -> float:
        """The most life the moves left may take from the opponent, less the life they have."""
        held: dict[str, float] = defaultdict(float)
        for p, v in marking.items():
            held[_same_tokens(p)] += v
        cards: dict[str, float] = defaultdict(float)
        for p, v in list(held.items()):
            parts = p.split(":")
            if len(parts) == 3 and parts[0] in COUNTED:
                cards[_base(_kind(p))] += v
            if parts[0] == "cvk" or parts[0] == "mana" and len(parts) == 2:
                held[BOTH + parts[1]] += v
        them = self.opponent
        life = held.get(f"startLife:{them}", 0.0) + held.get(f"lifeGained:{them}", 0.0) - held.get(self.goal, 0.0)

        def cap(kind: str) -> float:
            return cards.get(_base(kind), 0.0) or MANY

        def worn(kind: str) -> float:
            return sum(held.get(zone + kind, 0.0) for zone in TOUGHNESS)

        live = self._reachable(held)
        columns = sorted({self._column(i, cap, worn) for i in live} | {c for i in live for c in self._shifts(self._moves[i][0])})
        if not any(gain for _, gain in columns):
            return -life
        rows = {p: r for r, p in enumerate(sorted({p for takes, _ in columns for p, v in takes if v > 0}))}
        a = np.zeros((len(rows), len(columns)))
        for j, (takes, _) in enumerate(columns):
            for p, v in takes:
                if p in rows:
                    a[rows[p], j] = v
        there = [max(0.0, held.get(p, 0.0)) for p in rows]
        program = Program(a, np.array(there), np.array([gain for _, gain in columns]))
        margin = program.best - life
        if margin >= 0 and not program.reaches(life, WHOLE):
            return -1.0
        return margin
