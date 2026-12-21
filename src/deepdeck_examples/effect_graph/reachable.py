"""The transitions that can ever fire from one position: relaxed reachability grounding.

A net is built from two decklists, not a position. Most of its transitions never fire from a given
puzzle position: creature kinds no card ever makes (the `unlisted` kinds when nothing makes a token),
cards in no zone, combat pairs of kinds that never meet. `reachable` finds the transitions some
firing sequence from the marking may enable; `pruned` is the net without the others. No transition
that can fire is dropped, so a search on the pruned net is the search on the whole net: every move it
generates, every settle and every heuristic value are the same (see `Reach`; the view keeps the
whole net's goal relevance, `relaxed.relevance`, which a transition that never fires may extend).

The closure is an interval over-approximation (abstract interpretation with the intervals coarsened to
their start values or infinity), computed as a fixpoint over both players' transitions:

- each place `p` lies in `[lo[p], hi[p]]` in every marking reachable from the start. Each bound
  is the place's tokens at the start until a reachable transition may move it, then jumps: `hi` to
  infinity (a place that may grow may grow without bound), `lo` to 0 (a place something may take
  from, reset or empty by a transfer) or minus infinity (a weight with a negative floor, such as
  `carried`, may drive it below 0);
- a transition is *reachable* when, for every condition `PetriNet.enabled` tests, some values in the
  intervals may meet it: an input or a read `(p, w)` and a `>=` guard `p >= w` need
  `hi[p] >= lower(w)`; the generic part of a cost needs `hi[mana:side] >= lower(amount)` (the
  coloured pips it shares the pool with are left out: a weaker test). `lower(w)` / `upper(w)` are the
  least / greatest values a weight takes over the intervals: a `Lin` term reads `lo` or `hi` by the
  sign of its coefficient, taxes (`harmful` terms) included; an `Unless` is 0 when its place may hold
  a token, its inner weight when the place may be empty (both: the min / max of the two); a `Least`
  the min of its parts. Everything else `enabled` tests can only forbid a firing, so it is ignored:
  `<=` guards (at most, the inhibitors and prohibitions, the structural "has not lost"), `max_fires`
  (its `fired:` count) and the urgent-first rule of `enabled_transitions`;
- once a transition is reachable, what its firing may do widens the intervals: an output whose
  `upper(w) > 0` raises `hi`, one whose `lower(w) < 0` drops `lo` to minus infinity; an input whose
  `upper(w) > 0` drops `lo` to 0 (an input only takes what `enabled` saw there, so it never drives
  a place below 0; but `enabled` tests each input arc alone, so a place two inputs take may go
  below 0: minus infinity), one whose `lower(w) < 0` raises `hi`; a reset drops `lo` to 0; a transfer
  `a -> b` drops `lo[a]` to 0, raises `hi[b]` when `hi[a] > 0` and drops `lo[b]` to minus infinity
  when `lo[a] < 0`; the generic part of a cost drops the mana places' `lo` to 0 (and raises their
  `hi` when its amount, or a colour place, may be negative); a transition with `max_fires` raises
  its `fired:` count. An effect whose weight reads a place is applied again
  when that place widens.

Each place widens at most three times (`hi` once, `lo` twice), and a failed condition
is tested again only when a place it reads widens, so the fixpoint costs a few passes over the arcs.

Soundness: by induction on a firing sequence from the start, every marking it reaches lies in the
final intervals and every transition it fires was found reachable (a firing needs its conditions,
which the intervals then allow; its effects are inside the widening above). The same holds from
any marking inside the intervals (`Reach.covers`), since the closure from it is a subset: one
pruned net serves every later decision whose marking it covers.
"""

from __future__ import annotations

import copy
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from .petri import COLORS, Expr, Least, Lin, PetriNet, Transition, Unless

INF = math.inf


def _refs(e: Expr) -> set[str]:
    """Every place a weight reads (taxes and the `Unless` place included, unlike `Expr.places`)."""
    if isinstance(e, Lin):
        return {p for _, p, _ in e.terms}
    if isinstance(e, Unless):
        return {e.place} | _refs(e.inner)
    if isinstance(e, Least):
        return _refs(e.a) | _refs(e.b)
    raise TypeError(f"unknown weight {type(e).__name__}")


def _lower(e: Expr, lo: Mapping[str, float], hi: Mapping[str, float]) -> float:
    if isinstance(e, Lin):
        total = e.const
        for coef, place, _ in e.terms:
            if coef > 0:
                total += coef * lo.get(place, 0.0)
            elif coef < 0:
                total += coef * hi.get(place, 0.0)
        return max(e.floor, total)
    if isinstance(e, Unless):
        best = INF
        if hi.get(e.place, 0.0) > 0:
            best = 0.0
        if lo.get(e.place, 0.0) <= 0:
            best = min(best, _lower(e.inner, lo, hi))
        return best
    if isinstance(e, Least):
        return min(_lower(e.a, lo, hi), _lower(e.b, lo, hi))
    raise TypeError(f"unknown weight {type(e).__name__}")


def _upper(e: Expr, lo: Mapping[str, float], hi: Mapping[str, float]) -> float:
    if isinstance(e, Lin):
        total = e.const
        for coef, place, _ in e.terms:
            if coef > 0:
                total += coef * hi.get(place, 0.0)
            elif coef < 0:
                total += coef * lo.get(place, 0.0)
        return max(e.floor, total)
    if isinstance(e, Unless):
        best = -INF
        if hi.get(e.place, 0.0) > 0:
            best = 0.0
        if lo.get(e.place, 0.0) <= 0:
            best = max(best, _upper(e.inner, lo, hi))
        return best
    if isinstance(e, Least):
        return min(_upper(e.a, lo, hi), _upper(e.b, lo, hi))
    raise TypeError(f"unknown weight {type(e).__name__}")


def _conditions(t: Transition) -> list[tuple[str, Expr]]:
    """`place >= weight` tests `PetriNet.enabled` makes (the `<=` guards and `max_fires` left out)."""
    out = [*t.inputs, *t.reads]
    out += [(g.place, g.rhs) for g in t.guards if g.op == ">="]
    if t.generic is not None:
        out.append((f"mana:{t.generic[0]}", t.generic[1]))
    return out


@dataclass
class Reach:
    """The fixpoint: the reachable transitions (ids, in the net's order) and the place intervals
    (a place missing from `lo` / `hi` has 0 there)."""

    transitions: list[str]
    lo: dict[str, float]
    hi: dict[str, float]
    unbounded: frozenset[str] = field(default_factory=frozenset)

    def covers(self, marking: Mapping[str, float], unbounded: Iterable[str] = ()) -> bool:
        """`marking` lies inside the intervals (and the places asked to be unbounded are): every
        transition that can fire from it is in `transitions`."""
        for place in {*marking, *self.lo, *self.hi}:
            if not self.lo.get(place, 0.0) <= marking.get(place, 0.0) <= self.hi.get(place, 0.0):
                return False
        return all(self.hi.get(p, 0.0) == INF for p in unbounded)


def reachable(net: PetriNet, marking: Mapping[str, float], *, unbounded: Iterable[str] = (),
              start: Reach | None = None) -> Reach:
    """The transitions of `net` that may fire from `marking` (module docstring). `unbounded`: places
    the search may set outside the net (the opponent's hidden hand, `Hypotheses`), any value from 0
    up. `start`: an earlier fixpoint whose intervals are joined to the marking's, so the result
    covers both (a later decision's marking outside them)."""
    hi: dict[str, float] = defaultdict(float)
    lo: dict[str, float] = defaultdict(float)
    old_lo = start.lo if start is not None else {}
    old_hi = start.hi if start is not None else {}
    for place in {*marking, *old_lo, *old_hi}:
        value = marking.get(place, 0.0)
        hi[place] = max(value, old_hi.get(place, 0.0)) if start is not None else value
        lo[place] = min(value, old_lo.get(place, 0.0)) if start is not None else value
    unbounded = frozenset(unbounded) | (start.unbounded if start is not None else frozenset())
    for place in unbounded:
        hi[place] = INF
        lo[place] = min(lo[place], 0.0)
    transitions = list(net.transitions.values())
    conditions = [_conditions(t) for t in transitions]
    reached = [False] * len(transitions)
    waiting: dict[str, list[int]] = defaultdict(list)
    """Per place: the transitions whose failed condition its widening may meet."""
    effects: dict[str, list[int]] = defaultdict(list)
    """Per place: the reachable transitions with an effect weight reading it (applied again)."""
    grown: list[str] = []

    def widen_hi(place: str) -> None:
        if hi[place] != INF:
            hi[place] = INF
            grown.append(place)

    def lower_to(place: str, value: float) -> None:
        if value < lo[place]:
            lo[place] = value
            grown.append(place)

    def apply(t: Transition) -> None:
        """What a firing of `t` may do to the intervals (module docstring)."""
        for place, weight in t.outputs:
            if _upper(weight, lo, hi) > 0:
                widen_hi(place)
            if _lower(weight, lo, hi) < 0:
                lower_to(place, -INF)
        taken: set[str] = set()
        for place, weight in t.inputs:
            if _upper(weight, lo, hi) > 0:
                # an input takes at most what is there; a place taken by two inputs, each tested
                # alone by `enabled`, may go below 0
                lower_to(place, -INF if place in taken else 0.0)
                taken.add(place)
            if _lower(weight, lo, hi) < 0:
                widen_hi(place)
        for place in t.resets:
            lower_to(place, 0.0)
        if t.max_fires is not None:
            widen_hi(f"fired:{t.id}")
        for source, target in t.transfers:
            lower_to(source, 0.0)
            if hi[source] > 0:
                widen_hi(target)
            if lo[source] < 0:
                lower_to(target, -INF)
        if t.generic is not None:
            side, amount = t.generic
            pool = [f"mana:{side}", *(f"mana:{side}:{c}" for c in COLORS)]
            if _upper(amount, lo, hi) > 0:
                for place in pool:
                    lower_to(place, 0.0)
            for place in pool:
                # a negative amount, or a colour place below 0, pays by adding (`_pay_generic`)
                if _lower(amount, lo, hi) < 0 or lo[place] < 0:
                    widen_hi(place)

    def test(i: int) -> None:
        for place, weight in conditions[i]:
            if hi[place] < _lower(weight, lo, hi):
                for p in {place} | _refs(weight):
                    waiting[p].append(i)
                return
        reached[i] = True
        t = transitions[i]
        apply(t)
        # an effect read before a place widened may reach further now: applied again as it does
        watched: set[str] = set()
        for _, weight in [*t.outputs, *t.inputs]:
            watched |= _refs(weight)
        watched |= {source for source, _ in t.transfers}
        if t.generic is not None:
            watched |= _refs(t.generic[1]) | {f"mana:{t.generic[0]}:{c}" for c in COLORS}
        for p in watched:
            effects[p].append(i)

    for i in range(len(transitions)):
        test(i)
    while grown:
        place = grown.pop()
        for i in effects.get(place, ()):
            apply(transitions[i])
        for i in waiting.pop(place, ()):
            if not reached[i]:
                test(i)
    keep = [t.id for t, ok in zip(transitions, reached, strict=True) if ok]
    return Reach(keep, {p: v for p, v in lo.items() if v != 0.0}, {p: v for p, v in hi.items() if v != 0.0},
                 unbounded)


def _touched(t: Transition) -> set[str]:
    out: set[str] = set()
    for place, weight in [*t.inputs, *t.reads, *t.outputs]:
        out.add(place)
        out |= _refs(weight)
    for g in t.guards:
        out.add(g.place)
        out |= _refs(g.rhs)
    out.update(t.resets)
    for a, b in t.transfers:
        out |= {a, b}
    if t.generic is not None:
        side = t.generic[0]
        out |= {f"mana:{side}", *(f"mana:{side}:{c}" for c in COLORS)}
        out |= _refs(t.generic[1])
    if t.max_fires is not None:
        out.add(f"fired:{t.id}")
    return out


def pruned(net: PetriNet, reach: Reach, marking: Mapping[str, float] | None = None) -> PetriNet:
    """`net` with only the reachable transitions, and the places they touch or the marking holds,
    with the whole net's goal relevance (`relaxed.relevance`).
    A shallow copy: the kinds, cards and other tables are the net's own; the kernel is rebuilt
    (`netkernel.attach`) from the copy when a relaxation asks for it."""
    view = copy.copy(net)
    keep = set(reach.transitions)
    view.transitions = {tid: t for tid, t in net.transitions.items() if tid in keep}
    places: set[str] = {p for p, v in (marking or {}).items() if v}
    for t in view.transitions.values():
        places |= _touched(t)
    view.places = {p: place for p, place in net.places.items() if p in places}
    view.resolvers = {held: kept for held, steps in net.resolvers.items()
                      if (kept := [t for t in steps if t.id in keep])}
    from .relaxed import relevance

    view.relevance = {player: (frozenset(wanted), tuple(relevant))  # type: ignore[attr-defined]
                      for player in net.players for _, wanted, relevant in [relevance(net, player)]}
    """The whole net's relevance per player (`relaxed.relevance`): the relaxations and moves of a
    search on the view are the whole net's."""
    view._urgent = (-1, [])
    view._anchors = {}
    view.kernel = None
    return view

