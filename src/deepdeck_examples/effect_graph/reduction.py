"""Partial-order reduction for the AND-OR searches (`adversarial.py`): moves that commute, one order.

Two of my moves that leave the opponent no window (an attack declaration, a land: no AND node
follows them) and commute reach the same position in either order, so the second order is not
explored: a sleep set (Godefroid 1996) of size one level. When the moves at a node are tried in a
fixed order m_1, m_2, ..., the child reached by m_i sleeps on every earlier m_j that commutes with
it there: m_i then m_j is the position m_j then m_i, already explored from m_j's child (where m_i,
later in the order, is awake).

Soundness. Any line through a sleeping move is turned into an explored line by swapping adjacent
commuting moves (m_i m_j becomes m_j m_i); each swap makes the sequence of move ranks smaller in
lexicographic order, so swapping ends, on a line no sleep set cuts. The swapped line reaches the
same position at the same depth (no ply is spent: no window), and the first frontier node it
reaches (an opponent's window, a leaf, a chance node) is the same, so the max over the lines of a
region of my moves (its value, or whether one of them is proven) is unchanged. A node inside the
region may lose a line it could only reach through a sleeping move: only the region's root, which
never sleeps, keeps its exact value. The expectimax's root moves are valued one by one, so they get
no sleep set (`Expectimax.run`).

Commuting is decided on the arcs (`Footprint`), conservatively, at the node where the pair is
used. Moves m and n commute at marking s when:

- they share no transition, and every arc expression is one this module reads (`Lin`, `Unless`,
  `Least`): any other weight makes the pair dependent;
- neither overwrites (reset, transfer, generic mana payment) a place the other reads, takes,
  gives or overwrites;
- neither takes or gives tokens on a place the other reads (a read arc, a guard, an inhibitor, a
  weight's terms, a `max_fires` counter);
- on a place both take, the weights are constants, neither gives tokens back, and s holds enough
  for both: s[p] + delta_m(p) + delta_n(p) >= 0, so neither disables the other;
- both are quiet at s: no urgent transition fires after either (`settle` leaves the marking as the
  move left it). Then both orders reach one unsettled marking (token arithmetic commutes, every
  amount is read on places the other move leaves alone) and settle it the same way;
- the position after each is no terminal (a win, a loss, the turn's end) and keeps a finite
  relaxed h, so neither search prunes the swapped line (`adversarial.AndOrSearch.sleep_sets`).

The opponent's moves already come in one canonical order (`Node.after`); mana is a macro of each
move (`Mover.with_mana`), so neither branches on order here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .petri import COLORS, Expr, Least, Lin, PetriNet, Transition, Unless

NO_WINDOW = frozenset({"attack", "land"})
"""My move kinds the opponent cannot answer: their child is my node again (`my_children`)."""
EPSILON = 1e-9


def expr_places(expr: Expr) -> frozenset[str] | None:
    """Every place an arc weight reads, harmful terms and inhibitors included; None for an
    expression this module does not know (the move is then dependent on everything)."""
    if isinstance(expr, Lin):
        return frozenset(p for _, p, _ in expr.terms)
    if isinstance(expr, Unless):
        inner = expr_places(expr.inner)
        return None if inner is None else inner | {expr.place}
    if isinstance(expr, Least):
        a, b = expr_places(expr.a), expr_places(expr.b)
        return None if a is None or b is None else a | b
    return None


@dataclass(frozen=True)
class Footprint:
    """What firing a transition (or a move: several) reads and writes, by kind of access."""

    ids: frozenset[str] = frozenset()
    reads: frozenset[str] = frozenset()
    """Places whose tokens decide whether it is enabled or how much it moves: read arcs, guards,
    inhibitors, the terms of every weight, its `fired:` counter."""
    takes: frozenset[str] = frozenset()
    """Input places (tokens taken)."""
    gives: frozenset[str] = frozenset()
    """Output places (tokens added)."""
    overwrites: frozenset[str] = frozenset()
    """Places set rather than added to: resets, both ends of a transfer, the mana places a generic
    cost is paid from."""
    constant_takes: bool = True
    """Every input weight is a constant."""
    known: bool = True
    """Every arc expression was read; False makes the move dependent on everything."""

    def __or__(self, other: Footprint) -> Footprint:
        return Footprint(self.ids | other.ids, self.reads | other.reads, self.takes | other.takes,
                         self.gives | other.gives, self.overwrites | other.overwrites,
                         self.constant_takes and other.constant_takes, self.known and other.known)


def footprint(t: Transition) -> Footprint:
    reads: set[str] = set()
    known = True

    def read(expr: Expr) -> None:
        nonlocal known
        places = expr_places(expr)
        if places is None:
            known = False
        else:
            reads.update(places)

    for _, w in t.inputs:
        read(w)
    for p, w in t.reads:
        reads.add(p)
        read(w)
    for g in t.guards:
        reads.add(g.place)
        read(g.rhs)
    for _, w in t.outputs:
        read(w)
    overwrites = set(t.resets) | {p for pair in t.transfers for p in pair}
    if t.generic is not None:
        side, amount = t.generic
        read(amount)
        overwrites |= {f"mana:{side}", *(f"mana:{side}:{c}" for c in COLORS)}
    gives = {p for p, _ in t.outputs}
    if t.max_fires is not None:
        reads.add(f"fired:{t.id}")
        gives.add(f"fired:{t.id}")
    return Footprint(frozenset({t.id}), frozenset(reads), frozenset(p for p, _ in t.inputs), frozenset(gives),
                     frozenset(overwrites), all(w.constant() is not None for _, w in t.inputs), known)


class Commutation:
    """Footprints of a net's transitions (computed once each) and the commute test on two moves."""

    def __init__(self, net: PetriNet) -> None:
        self.net = net
        self._prints: dict[str, Footprint] = {}

    def of(self, transitions: Sequence[str]) -> Footprint:
        out = Footprint()
        for tid in transitions:
            if tid not in self._prints:
                self._prints[tid] = footprint(self.net.transitions[tid])
            out = out | self._prints[tid]
        return out

    def commute(self, a: Sequence[str], b: Sequence[str], marking: Mapping[str, float],
                after_a: Mapping[str, float], after_b: Mapping[str, float]) -> bool:
        """Moves `a` and `b` (their transitions, as fired from `marking`, giving the quiet markings
        `after_a` and `after_b`) reach the same marking in either order (see the module docstring;
        quietness and the positions' status are the caller's)."""
        fa, fb = self.of(a), self.of(b)
        if not (fa.known and fb.known) or fa.ids & fb.ids:
            return False
        if fa.overwrites & (fb.reads | fb.takes | fb.gives | fb.overwrites):
            return False
        if fb.overwrites & (fa.reads | fa.takes | fa.gives):
            return False
        if (fa.takes | fa.gives) & fb.reads or (fb.takes | fb.gives) & fa.reads:
            return False
        shared = fa.takes & fb.takes
        if shared:
            if not (fa.constant_takes and fb.constant_takes) or shared & (fa.gives | fb.gives):
                return False
            for p in shared:
                before = marking.get(p, 0.0)
                if after_a.get(p, 0.0) + after_b.get(p, 0.0) - before < -EPSILON:
                    return False  # not enough for both: one disables the other
        return True
